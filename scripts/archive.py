#!/usr/bin/env python3
"""Archive public Linux submissions without applying them."""
import argparse
import csv
import email.policy
import gzip
import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import zlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[1]
CONFIG = tomllib.loads((ROOT / 'config.toml').read_text())
RULES = tomllib.loads((ROOT / 'overrides.toml').read_text())
EMAILS = [a.lower() for a in CONFIG['emails']]
RELAYS = {'devnull+' + a.replace('@', '.') + '@kernel.org': a for a in EMAILS}
LORE = 'https://lore.kernel.org/all/'
INDEX = 'data/archive.json'
DB = '.cache/linux.git'
MAIN = 'torvalds/linux'
GH = 'https://github.com/torvalds/linux'
KERNEL = 'https://git.kernel.org/pub/scm/linux/kernel/git/'
MIRROR = 'https://kernel.googlesource.com/pub/scm/linux/kernel/git/'
ERRORS = []
REVIEW = []


def require(ok, why):
    if not ok:
        raise ValueError(why)


def safe(name):
    p = Path(name)
    require(not p.is_absolute() and '..' not in p.parts and
            not any(x.is_symlink() for x in (p, *p.parents)), f'unsafe path {p}')
    return p


def write(name, body):
    p = safe(name)
    if isinstance(body, str):
        body = body.encode()
    if p.exists() and p.read_bytes() == body:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        f.write(body)
    os.chmod(f.name, 0o644)
    os.replace(f.name, p)


def digest(b):
    return hashlib.sha256(b).hexdigest()


def run(*args, data=None, timeout=90):
    return subprocess.run(args, input=data, capture_output=True, check=True,
                          timeout=timeout, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_NO_LAZY_FETCH': '1'}).stdout


def mid(value):
    value = str(value or '').strip().strip('<>').strip()
    require(re.fullmatch(r'[^<>\s@]+@[^<>\s@]+', value) and value.isprintable(), 'invalid Message-ID')
    return value


def lore(value):
    return LORE + quote(mid(value), safe='@') + '/'


def unpack(data):
    if data.startswith(b'\x1f\x8b'):
        data = gzip.decompress(data)
    sep = rb'(?m)^From mboxrd@z Thu Jan  1 00:00:00 1970\r?\n'
    require(re.match(sep, data) and data.endswith(b'\n'), 'empty, HTML or incomplete mbox')
    parts = re.split(sep, data)[1:]
    require(all(b'\n\n' in p.replace(b'\r\n', b'\n') for p in parts), 'damaged mbox')
    return [re.sub(br'(?m)^>(>*From )', br'\1', p) for p in parts]


def fetch(url, post=False, raw=False):
    for attempt in range(3):
        time.sleep(.4 * 3**attempt)
        try:
            response = run('curl', '-q', '-sSL', '--proto', '=https', '--max-time', '60',
                           '--max-filesize', '100000000', '-w', '%{http_code}',
                           *(['-d', ''] if post else []), url)
            b, code = response[:-3], response[-3:]
            if post and code == b'404' and b.strip() == b'No results found':
                return []
            require(code == b'200', f'HTTP {code.decode(errors="replace")}')
            if raw:
                require(re.search(br'(?im)^Message-ID:', b) and b.endswith(b'\n')
                        and not b.lstrip().startswith(b'<'), 'invalid raw message')
                return [b]
            return unpack(b)
        except (OSError, EOFError, ValueError, zlib.error, subprocess.SubprocessError) as exc:
            if attempt == 2:
                raise RuntimeError(f'{url} failed ({exc})') from exc


def search(query):
    return fetch(LORE + '?x=m&q=' + quote(query, safe=''), post=True)


def patch_id(diff):
    ids = run('git', 'patch-id', '--stable', data=diff).split()
    return ids[0].decode() if len(ids) == 2 else None


def paths(diff):
    return sorted(set(re.findall(r'^diff --git a/.+? b/(.+)$', diff.decode(errors='replace'), re.M)))


def info(raw):
    with tempfile.TemporaryDirectory() as tmp:
        msg, patch = Path(tmp)/'msg', Path(tmp)/'diff'
        out = run('git', 'mailinfo', '--no-scissors', str(msg), str(patch), data=raw)
        headers = dict(line.split(': ', 1) for line in out.decode(errors='replace').splitlines()
                       if ': ' in line)
        return headers, msg.read_bytes(), patch.read_bytes()


def linked(body):
    ids = set()
    for url in re.findall(r'(?im)^Link:\s*<?https?://(?:patch\.msgid\.link/|'
                          r'lore\.kernel\.org/(?:[^/\s]+/)?)([^\s<>]+)', body):
        ids.add(unquote(url.rstrip('/')))
    ids.update(re.findall(r'(?im)^Message-ID:\s*<?([^<>\s]+)', body))
    return ids


def message(raw):
    try:
        m = email.message_from_bytes(raw, policy=email.policy.default)
        return m, mid(m['Message-ID'])
    except (ValueError, IndexError, email.errors.MessageError):
        REVIEW.append((digest(raw), 'invalid Message-ID'))
        return None, None


def parse(raw, headers=None):
    m, ident = headers or message(raw)
    if not ident:
        return None
    subject = ' '.join(str(m['Subject'] or '').split())
    sender = parseaddr(str(m['From']))[1].lower()
    submitter = RELAYS.get(sender, sender)
    if re.match(r'(?i)^(re|fw|fwd|aw):', subject) or re.search(
            r'(?i)\[(?:test|preview|stable|PATCH \d+\.\d+)\b|^RFC TEST', subject):
        return None
    if submitter not in EMAILS or 'b4-sent.feeds' in str(m['List-ID']):
        if submitter not in EMAILS and 'Liu Changjie' in str(m['From']) and 'PATCH' in subject:
            REVIEW.append((ident, 'unknown sender'))
        return None
    recipient = ' '.join(str(m[k] or '') for k in ('List-ID', 'To', 'Cc'))
    if not re.search(r'(?:vger\.kernel\.org|lists\.(?:linux\.dev|infradead\.org)|'
                     r'linux-[\w-]+@|devicetree@|netdev@)', recipient, re.I):
        REVIEW.append((ident, 'verify project/list'))
        return None
    prefix = ''.join(re.findall(r'\[[^]]+\]', subject))
    part = re.search(r'\b(\d+)/(\d+)\b', prefix)
    if part and any(len(x) > 4 for x in part.groups()):
        REVIEW.append((ident, 'invalid numbering'))
        return None
    n, total = map(int, part.groups()) if part else (1, 1)
    version = re.search(r'(?i)\bv(\d+)\b', prefix)
    if not total or n > total or (version and len(version[1]) > 4):
        REVIEW.append((ident, 'invalid numbering'))
        return None
    try:
        sent = parsedate_to_datetime(str(m['Date']))
    except (ValueError, TypeError, OverflowError):
        REVIEW.append((ident, 'invalid Date'))
        return None
    meta, msg, diff = info(raw)
    author = meta.get('Email', '').lower()
    body = msg.decode(errors='replace')
    if sender in RELAYS:
        contacts = {parseaddr(str(m[k]))[1].lower() for k in
                    ('Reply-To', 'X-Original-From', 'X-B4-Original-From')}
        if submitter not in contacts and (author != submitter or not n):
            REVIEW.append((ident, 'relay identity'))
            return None
    pid = patch_id(diff) if diff else None
    files = paths(diff)
    if n and not (pid and files and re.search(br'(?m)^(?:@@ |GIT binary patch|rename from |new mode )', diff)):
        if 'PATCH' in prefix.upper() or diff:
            REVIEW.append((ident, 'inspect format'))
        return None
    if not n and (pid or not re.search(r'(?i)\b(PATCH|RFC|RESEND)\b', prefix)):
        REVIEW.append((ident, 'inspect cover'))
        return None
    refs = re.findall('<([^<>]+)>', str(m['References'] or '') + str(m['In-Reply-To'] or ''))
    change = re.search(r'(?im)^change-id:\s*(\S+)', body + '\n' + diff.decode(errors='replace'))
    return dict(id=ident, subject=subject, date=sent.isoformat(),
                author=author, name=meta.get('Author', ''), submitter=submitter,
                via='relay' if sender in RELAYS else 'direct', delegated=bool(n and author not in EMAILS),
                version=int(version[1]) if version else 1, resend=bool(re.search('(?i)resend', prefix)),
                number=n, total=total, lore=lore(ident), thread=refs[-1] if refs else ident,
                references=sorted(set(refs) | linked(body)), change_id=change[1] if change else '',
                files=files, patch_id=pid, sha256=digest(raw), status='Submitted' if n else 'Cover',
                evidence=[], commit_text=digest(msg.split(b'_______________________________________________')[0].strip()))


def seeds(path):
    if not path.exists():
        return []
    text = path.read_text(encoding='utf-8')
    block = text.rsplit("<!-- OUTLOOK_SEEDS_BEGIN -->", 1)[1]
    tsv = block.split("\x60\x60\x60tsv\n", 1)[1].split("\n\x60\x60\x60", 1)[0]
    rows = list(csv.DictReader(io.StringIO(tsv), delimiter="\t"))
    assert len(rows) == len({r["message_id"] for r in rows}) == 53
    return rows


def slug(text):
    return re.sub('[^a-z0-9]+', '-', text.lower()).strip('-')[:70].rstrip('-') or 'patch'


def group(records):
    known = {}
    for r in records.values():
        key = RULES['message'].get(r['id']) or r.get('series')
        hints = {v for k, v in RULES['series'].items() if k.lower() in r['subject'].lower()}
        if not key and len(hints) == 1:
            key = hints.pop()
        if key:
            known[r['id']] = key
    ordered = sorted(records.values(), key=lambda r: (r['number'], r['date'], r['id']))
    slots = {}
    resends = defaultdict(list)
    for r in ordered:
        ident = r['id']
        key = known.get(ident)
        if not key:
            related = {known[x] for x in r['references'] if x in known}
            for other in records.values():
                if other['id'] not in known or other['submitter'] != r['submitter']:
                    continue
                if (r['change_id'] and r['change_id'] == other['change_id'] or
                    r['total'] > 1 and other['total'] == r['total'] and
                    other['version'] == r['version'] and other['resend'] == r['resend'] and
                    other['date'][:10] == r['date'][:10] and other['number'] != r['number'] and
                    (r['thread'] == other['thread'] or
                     set(r['files']).intersection(other['files']))):
                    related.add(known[other['id']])
            if len(related) == 1:
                key = related.pop()
            else:
                key = 'other/' + digest(ident.encode())
                if related or r['total'] > 1 and r['number']:
                    REVIEW.append((ident, 'verify series'))
        require(re.fullmatch('[a-z0-9-]+/[a-z0-9-]+', key), 'invalid series')
        r['series'] = known[ident] = key
        rev = f"v{r['version']}"
        if r['resend']:
            batches = resends[key, rev]
            matches = [i for i, root in enumerate(batches, 1)
                       if root in r['references'] or root == r['thread']]
            if not matches and r['number'] and r['total'] > 1:
                matches = [i for i in range(1, len(batches) + 1)
                           if (key, f'{rev}/resend-{i}', r['number']) not in slots]
            require(len(matches) <= 1, 'ambiguous resend ' + ident)
            if not matches or r['number'] == 0 or r['total'] == 1:
                batches.append(ident)
                matches = [len(batches)]
            rev += f'/resend-{matches[0]}'
        r['revision'] = rev
        slot = (key, rev, r['number'])
        if slot in slots:
            write('.cache/review.tsv', f'{ident}\tconflicting slot with {slots[slot]}\n')
            raise ValueError(f'conflicting series slot {slot}, check overrides')
        slots[slot] = ident
        title = re.sub(r'^(?:\[[^]]+\]\s*)+', '', r['subject'])
        filename = f"{r['number']:04}-{slug(title)}.patch" if r['number'] else '0000-cover.eml'
        r['path'] = f'patches/{key}/{rev}/{filename}'


def sync(db, args):
    rows = seeds(Path(args.task))
    found, copies, rejected = {}, {}, {}
    forwards = defaultdict(set)
    coverage = []
    old = db['messages']

    def consume(raws, source):
        ids = set()
        for raw in sorted(set(raws), key=len):
            m, ident = message(raw)
            if not ident:
                continue
            ids.add(ident)
            if ident in RULES['exclude']:
                rejected[ident] = 'manual exclusion'
                continue
            if ident in copies and copies[ident] == raw:
                continue
            r = parse(raw, (m, ident))
            if not r:
                rejected[ident] = 'not a verified submission'
                if (parseaddr(str(m['From']))[1].lower() not in (*EMAILS, *RELAYS)
                        and re.match(r'(?i)^\[PATCH', str(m['Subject'])) and any(a.encode() in raw for a in EMAILS)):
                    meta, msg, diff = info(raw)
                    if meta.get('Email', '').lower() in EMAILS and paths(diff):
                        for link in linked(msg.decode(errors='replace')):
                            forwards[link].add(ident)
                continue
            prior = found.get(ident) or old.get(ident)
            if prior:
                require(all(prior[k] == r[k] for k in
                            ('author', 'subject', 'patch_id', 'commit_text', 'files', 'date')),
                        'conflicting Message-ID ' + ident)
            if ident not in found:
                found[ident], copies[ident] = r, raw
        coverage.append(f'{source}\t{len(raws)}\t{len(ids)}')
        return ids

    primary = [f'{f}:{a}' for a in EMAILS for f in ('f', 'b')]
    primary_ids = set()
    for q in primary + ['f:' + k for k in RELAYS] + CONFIG['search']:
        try:
            ids = consume(search(q), q)
            if q in primary:
                primary_ids.update(ids)
        except RuntimeError as e:
            ERRORS.append(str(e))
    if not primary_ids.intersection(found):
        ERRORS.append('empty primary author and body searches')
    sources = {}
    for ident in sorted({r['message_id'] for r in rows} | set(args.mid)):
        if ident in found:
            sources[ident] = 'search'
            continue
        hint = next((r['topic'] for r in rows if r['message_id'] == ident), '')
        failures = []
        for method in ['raw', 't.mbox.gz', 'subject']:
            try:
                if method == 'subject':
                    if not hint:
                        continue
                    raws = search('s:"' + hint.replace('-', ' ') + '"')
                else:
                    raws = fetch(lore(ident) + method, raw=method == 'raw')
                consume(raws, method + ':' + ident)
            except RuntimeError as exc:
                failures.append(str(exc))
            if ident in found:
                sources[ident] = method
                break
        if ident not in found:
            sources[ident] = rejected.get(ident) or ('request failed' if failures else 'missing')
            ERRORS.append(ident + ' ' + sources[ident])
    write('.cache/coverage.tsv', 'all receive dates\tcopies\tunique IDs\n' + '\n'.join(coverage) + '\n')
    audit = ['message_id\tresult\tsource\turl']
    for row in rows:
        ident = row['message_id']
        audit.append('\t'.join([ident, 'hit' if ident in found else sources[ident],
                                sources[ident], found.get(ident, {}).get('lore', '')]))
    if rows:
        write('.cache/audit.tsv', '\n'.join(audit) + '\n')
    for ident in old.keys() - found.keys():
        REVIEW.append((ident, 'absent from current search, retained'))
    if old and not any(i in old for i in found):
        ERRORS.append('search did not return any archived ID')
    require(found, 'no verified submissions, retry sync')
    records = {**old, **{i:r for i,r in found.items() if i not in old}}
    group(records)
    for ident, r in records.items():
        r['forwards'] = sorted(set(r.get('forwards', [])) | (forwards[ident] - {ident}))
        p = safe(r['path'])
        if ident in old:
            require(p.is_file() and digest(p.read_bytes()) == r['sha256'], f'changed archive {p}')
        else:
            require(not p.exists() or p.read_bytes() == copies[ident], f'collision {p}')
    for ident in found.keys() - old.keys():
        write(records[ident]['path'], copies[ident])
    print('Public submissions', dict(Counter(r['submitter'] for r in found.values())))
    db['messages'] = records


def git(*args, **kw):
    return run('git', '-C', DB, *args, **kw).decode().strip()


def ancestor(sha, tip):
    try:
        git('merge-base', '--is-ancestor', sha, tip)
        return True
    except subprocess.CalledProcessError as e:
        if e.returncode != 1:
            raise
        return False


def version_key(tag):
    return tuple(map(int, tag[1:].split('.')))


def releases(refs):
    tags = {}
    for line in refs.splitlines():
        sha, ref = line.split()
        tag = ref.removeprefix('refs/tags/').removesuffix('^{}')
        if re.fullmatch(r'v\d+\.\d+', tag) and (tag not in tags or ref.endswith('^{}')):
            tags[tag] = sha
    return sorted(tags.items(), key=lambda t: version_key(t[0]))


def first_release(sha, tags):
    # Require the preceding official tag too, to bracket a shallow history.
    previous = None
    for name, tip in tags:
        if tip is None:
            previous = None
        elif ancestor(sha, tip):
            if previous and ancestor(previous, tip) and not ancestor(sha, previous):
                return name
            return None
        else:
            previous = tip
    return None


def remote_refs(*args):
    for attempt in range(3):
        try:
            return git('ls-remote', *args, timeout=60)
        except subprocess.SubprocessError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def fetch_gap(tree, branch, tip):
    ref = f'refs/archive/{tree}/{branch}'
    base = git('rev-parse', '--verify', ref)
    require(all(re.fullmatch('[0-9a-f]{40}', s) for s in (base, tip)), 'invalid branch tip')
    print(f'Fetching {tree}/{branch} from kernel.org at {tip}', flush=True)

    # Omit thin-pack in Git protocol v2. The filtered mirror lacks delta bases.
    def packet(line):
        return f'{len(line)+5:04x}{line}\n'.encode()

    request = (packet('command=fetch') + b'0001' + packet('no-progress') +
               packet('want ' + tip) + packet('have ' + base) + packet('done') + b'0000')
    response = io.BytesIO(run('curl', '-q', '-fsS', '--max-time', '60',
                              '--max-filesize', '33554432', '-H', 'Git-Protocol: version=2',
                              '-H', 'Content-Type: application/x-git-upload-pack-request',
                              '--data-binary', '@-', KERNEL + tree + '.git/git-upload-pack',
                              data=request))
    section = packet('packfile')
    require(response.read(len(section)) == section, 'missing Git packfile section')
    pack = bytearray()
    while (header := response.read(4)) != b'0000':
        require(re.fullmatch(b'[0-9a-f]{4}', header), 'invalid Git packet length')
        size = int(header, 16) - 5
        require(size > 0 and response.read(1) == b'\x01', 'unexpected Git sideband')
        pack.extend(response.read(size))
    require(not response.read(1) and pack.startswith(b'PACK'), 'invalid Git pack')
    git('index-pack', '--stdin', '--promisor', data=bytes(pack))
    require(exists(tip), 'canonical commit missing from pack')
    git('rev-list', '--count', tip, '^' + base)
    git('update-ref', ref, tip, base)


def refs(tree, branches, since):
    main = tree == MAIN
    optional = CONFIG.get('optional_branches', {}).get(tree, [])
    branches = branches + optional
    url = GH + '.git' if main else KERNEL + tree + '.git'
    print('Checking', tree, flush=True)
    lines = remote_refs('--symref', url, 'HEAD', *['refs/heads/' + b for b in branches]).splitlines()
    tips = {s.split()[1].removeprefix('refs/heads/'):s.split()[0] for s in lines
            if re.match(r'[a-f0-9]{40}\s+refs/heads/', s)}
    for branch in branches:
        if branch not in tips and branch not in optional:
            ERRORS.append(f'missing ref {tree}/{branch}')
    # Replication can trail a freshly advertised kernel.org branch tip.
    for delay in ((0,) if main else (0, 30)):
        pending = [b for b in branches if b in tips and not exists(tips[b])]
        if not pending:
            break
        if delay:
            print(f'{tree} waiting {delay}s for mirror replication', flush=True)
            time.sleep(delay)
        # kernel.org does not advertise filtering. Verify mirror objects against canonical refs.
        shallow = ['--shallow-since=' + since] if main and not safe(DB + '/archive-start').exists() else []
        git('fetch', '--no-tags', '--filter=tree:0', *shallow,
            'torvalds' if main else MIRROR + tree,
            *['+refs/heads/' + b + ':refs/archive/' + tree + '/' + b for b in pending], timeout=480)
    result = {}
    for branch in branches:
        if branch in tips:
            if not main and not exists(tips[branch]):
                fetch_gap(tree, branch, tips[branch])
            require(exists(tips[branch]), f'{tree}/{branch} mirror lag, retry')
            result[tree,branch] = tips[branch]
    return result


def exists(sha):
    try:
        return git('--no-lazy-fetch', 'cat-file', '-t', sha) == 'commit'
    except subprocess.CalledProcessError:
        return False


def commit_url(tree, sha):
    require(tree in [MAIN, *CONFIG['branches']] and re.fullmatch('[0-9a-f]{40}', sha), 'bad source')
    return (GH + '/commit/' if tree == MAIN else KERNEL + tree + '.git/commit/?id=') + sha


def get_diff(tree, sha):
    import base64
    url = commit_url(tree, sha)
    try:
        return run('git', '-C', DB, '--no-lazy-fetch', 'show', '--format=', '--no-ext-diff',
                   '--no-textconv', sha)
    except subprocess.CalledProcessError:
        # A tree:0 clone lacks blobs. Retrieve only this commit's diff.
        p = safe('.cache/' + sha + '.diff-cache')
        if not p.exists():
            url = url + '.diff' if tree == MAIN else MIRROR + tree + '/+/' + sha + '%5E!/?format=TEXT'
            b = run('curl', '-q', '-fsSL', '--proto', '=https', '--max-time', '60', '--retry', '2',
                    url, timeout=195)
            if tree != MAIN:
                b = base64.b64decode(b)
            require(b.startswith(b'diff --git ') and b.endswith(b'\n') and patch_id(b), 'invalid diff')
            write(p, b)
        return p.read_bytes()


def match(patches, author, body, diff):
    candidates = [p for p in patches if not p['delegated'] and p['author'] == author]
    links = linked(body)
    pid = patch_id(diff)
    exact = [p for p in candidates if p['id'] in links]
    if exact:
        if len(exact) == 1 and set(exact[0]['files']) == set(paths(diff)):
            p = exact[0]
            if p['patch_id'] == pid:
                return p, 'Message-ID + patch-id'
            _, _, original = info(safe(p['path']).read_bytes())
            def edits(b):
                return {line.strip() for line in b.splitlines() if line[:1] in (b'+', b'-')
                        and not line.startswith((b'+++', b'---')) and len(line.strip()) > 5}
            a, b = edits(original), edits(diff)
            if a and len(a & b) >= .6 * max(len(a), len(b)):
                return p, 'Message-ID + paths + edits'
        return None, 'ambiguous links or changed diff'
    same = [p for p in candidates if pid and p['patch_id'] == pid]
    if len(same) == 1:
        return same[0], 'unique stable patch-id'
    return None, 'shared patch-id' if same else 'unmatched author commit'


def evidence_status(r):
    active = r['evidence']
    if any(e['release'] for e in active):
        return 'Released'
    if any(e['tree'] == MAIN for e in active):
        return 'Mainlined'
    if active:
        return 'Applied'
    if r.get('previous'):
        return 'Needs verification'
    return 'Submitted' if r['number'] else 'Cover'


def status(db):
    records = list(db['messages'].values())
    patches = [r for r in records if r['number']]
    require(patches, 'run sync first')
    since = (min(date.fromisoformat(r['date'][:10]) for r in records) - timedelta(days=120)).isoformat()
    if not safe(DB).exists():
        run('git', 'init', '--bare', DB)
        git('remote', 'add', 'torvalds', GH + '.git')
    require(git('remote', 'get-url', 'torvalds') == GH + '.git', 'unexpected mainline source')
    start = safe(DB + '/archive-start')
    if start.exists() and start.read_text() > since:
        git('fetch', '--no-tags', '--filter=tree:0', '--shallow-since=' + since,
            'torvalds', '+refs/heads/master:refs/archive/main', timeout=480)
    heads = refs(MAIN, ['master'], since)
    require((MAIN, 'master') in heads, 'missing mainline master')
    main = heads[MAIN, 'master']
    write(start, since)
    tags = []
    try:
        remote_tags = releases(remote_refs('--tags', GH + '.git', 'v*'))
        require(remote_tags, 'no mainline tags')
        for tag, sha in reversed(remote_tags):
            if not exists(sha):
                break
            tags.insert(0, (tag, sha))
        require(len(tags) >= 2, 'missing official tag range')
    except (ValueError, subprocess.SubprocessError) as exc:
        ERRORS.append('tags: ' + str(exc))
    unavailable = set()
    for tree, branches in CONFIG['branches'].items():
        try:
            heads.update(refs(tree, branches, since))
            unavailable.update((tree, b) for b in branches if (tree, b) not in heads)
        except (ValueError, subprocess.SubprocessError) as exc:
            ERRORS.append(tree + ' ' + str(exc))
            unavailable.update((tree, b) for b in branches + CONFIG.get('optional_branches', {}).get(tree, []))
    print(f'Checked {len(heads)} branch tips and {len(tags)} release tags since {since}', flush=True)
    tips = list(set(heads.values()))
    authors = git('log', '--no-merges', '-i', '--fixed-strings', *['--author=<' + a + '>' for a in EMAILS],
                  '--format=%H %ae', *tips).splitlines()
    matches = defaultdict(list)
    failed_diffs = set()
    for line in authors:
        sha, author = line.split()
        author = author.lower()
        if author not in EMAILS:
            continue
        origins = [(MAIN, 'master')] if ancestor(sha, main) else [
            key for key, tip in heads.items() if key[0] != MAIN and ancestor(sha, tip)]
        require(origins, 'unreachable ' + sha)
        body = git('log', '-1', '--format=%B', sha)
        try:
            diff = get_diff(origins[0][0], sha)
        except (ValueError, subprocess.SubprocessError) as exc:
            ERRORS.append(sha + ' ' + str(exc))
            failed_diffs.add(sha)
            continue
        r, method = match(patches, author, body, diff)
        if not r:
            REVIEW.append((sha, method))
            continue
        for tree, branch in origins:
            release = first_release(sha, tags) if tree == MAIN else None
            matches[r['id']].append(dict(sha=sha, tree=tree, branch=branch, method=method,
                                         url=commit_url(tree, sha), release=release))
    tested = db['tested']
    for sha in git('log', '--format=%H', '-i', '--fixed-strings',
                   *['--grep=<' + a + '>' for a in EMAILS], main).splitlines():
        body = git('log', '-1', '--format=%B', sha)
        trailers = run('git', 'interpret-trailers', '--parse', data=body.encode()).decode()
        if set(re.findall(r'(?m)^tested-by:.*<([^>]+)>', trailers.lower())).intersection(EMAILS):
            tested[sha] = dict(subject=body.splitlines()[0], url=commit_url(MAIN, sha),
                               release=first_release(sha, tags) or tested.get(sha, {}).get('release'))
    for r in patches:
        new = matches[r['id']]
        mainlined = any(n['tree'] == MAIN for n in new)
        for e in r['evidence']:
            key = e['tree'], e['branch']
            current = next((n for n in new if (n['tree'], n['branch']) == key
                            and n['sha'] == e['sha']), None)
            if current:
                current['release'] = current['release'] or e['release']
                # Gitiles can split hunks differently from git show for the same commit.
                if (e['method'] == 'Message-ID + patch-id' and
                        current['method'] == 'Message-ID + paths + edits'):
                    current['method'] = e['method']
                continue
            if mainlined and e['tree'] != MAIN:
                continue
            if key in unavailable or e['sha'] in failed_diffs:
                new.append(e)
                continue
            reachable = key in heads and exists(e['sha']) and ancestor(e['sha'], heads[key])
            reason = 'match lost' if reachable else 'ref changed'
            REVIEW.append((r['id'], reason + ' ' + e['sha']))
            r.setdefault('previous', {})[e['sha']] = e
        for e in new:
            r.get('previous', {}).pop(e['sha'], None)
        if not r.get('previous'):
            r.pop('previous', None)
        r['evidence'] = sorted(new, key=lambda e: (e['tree'], e['branch'], e['sha']))
        r['status'] = evidence_status(r)
        for e in new:
            if e['tree'] == MAIN:
                reverts = git('log', '--format=%H', '--fixed-strings',
                              '--grep=This reverts commit ' + e['sha'], main).splitlines()
                if reverts:
                    r['reverts'] = sorted(reverts)


def esc(s):
    return re.sub(r'([\\\x60*_[\]{}()|!#~])', r'\\\1', html.escape(' '.join(s.split())))


def evidence(e):
    url = commit_url(e['tree'], e['sha'])
    return f"[{esc(e['tree'] + '/' + e['branch'])} {e['sha'][:12]}]({url})"


def aggregate(batch):
    patches = [r for r in batch if r['number']]
    total = batch[0]['total']
    landed = sum(r['status'] in ('Mainlined','Released') for r in patches)
    states = {r['status'] for r in patches}
    if len(patches) != total or 'Needs verification' in states:
        state = 'Needs verification'
    elif len(states) == 1:
        state = states.pop()
    elif landed == total:
        state = 'Mainlined'
    else:
        state = 'Partial'
    return f'{landed}/{total}', state


def mail_time(r):
    sent = datetime.fromisoformat(r['date'])
    # RFC 5322 -0000 denotes UTC without local timezone information.
    return sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)


def documents(db):
    rows = list(db['messages'].values())
    groups = defaultdict(list)
    for r in rows:
        resend = int(r['revision'].split('-')[-1]) if r['resend'] else 0
        groups[r['series'],r['version'],resend].append(r)
    covers = sum(not r['number'] for r in rows)
    commits = {e['sha'] for r in rows for e in r['evidence'] if e['tree'] == MAIN}
    summary = [f"{len(rows)} public submission emails · {len(rows)-covers} patches · {covers} covers · "
               f"{len(groups)} revisions including resends · {len(commits)} distinct mainline author commits",
               '', '## Latest revisions', '',
               '| Series | Revision | Date | Subsystem | Mainline | Status | Lore | Maintainer | Mainline commit | First release | Files |',
               '|---|---|---|---|---|---|---|---|---|---|---|']
    history = ['# Submission history', '', 'Each row links to the public email and its archived bytes. '
               'Numbers identify individual patches. A cover has number zero.', '']
    latest = {k[0]:k for k in sorted(groups)}
    for key in sorted(groups, key=lambda k:(max(map(mail_time, groups[k])), k), reverse=True):
        batch = sorted(groups[key], key=lambda r:r['number'])
        top = batch[0]
        title = esc(re.sub(r'^(?:\[[^]]+\]\s*)+', '', top['subject']))
        rev = f'v{key[1]}' + (f' RESEND {key[2]}' if key[2] else '')
        directory = Path(top['path']).parent.as_posix()
        if latest[key[0]] == key:
            count, state = aggregate(batch)
            ev = [e for r in batch for e in r['evidence']]
            maint = '<br>'.join(evidence(e) for e in ev if e['tree'] != MAIN)
            land = '<br>'.join(evidence(e) for e in ev if e['tree'] == MAIN)
            versions = ', '.join(sorted({e['release'] for e in ev if e['release']}, key=version_key))
            summary.append(f"| {title} | {rev} | {top['date'][:10]} | {key[0].split('/')[0]} | {count} | "
                           f"{state} | [thread]({top['lore']}) | {maint or '–'} | {land or '–'} | "
                           f"{versions or '–'} | [files]({directory}/) |")
        history.extend([f"## {key[0]} {rev}", '', '| Date | No. | Submission | Status | Evidence |',
                        '|---|---|---|---|---|'])
        for r in batch:
            details = [' '.join(filter(None, (evidence(e), esc(e['method']), e['release'])))
                       for e in r['evidence']]
            details.extend(f'[forward]({lore(i)})' for i in r['forwards'])
            details.extend('[revert](' + commit_url(MAIN,s) + ')' for s in r.get('reverts', []))
            details.extend('Previous ' + evidence(e) for e in r.get('previous', {}).values())
            state = r['status'] + (' (on behalf of another author)' if r['delegated'] else '')
            history.append(f"| {r['date'][:10]} | [{r['number']}/{r['total']}]({r['path']}) | "
                           f"[{esc(r['subject'])}]({r['lore']}) | {state} | {'<br>'.join(details).strip() or '–'} |")
        history.append('')
    tested = ['', '## Tested-by contributions', '']
    for sha, t in sorted(db['tested'].items()):
        tested.append(f"- [{esc(t['subject'])}]({commit_url(MAIN,sha)}) · {t['release'] or 'Mainlined'}")
    start, end = '<!-- archive:start -->', '<!-- archive:end -->'
    path = safe('README.md')
    template = path.read_text() if path.exists() else (
        '# Liu Changjie’s Linux kernel patches\n\n[All revisions and evidence](CONTRIBUTIONS.md) · '
        '[Maintenance](docs/maintenance.md) · [Machine-readable index](data/archive.json)\n\n'
        + start + '\n' + end + '\n')
    require(template.count(start) == template.count(end) == 1 and template.index(start) < template.index(end),
            'README markers missing')
    readme = template.split(start)[0] + '\n'.join([start, '', *summary, *tested, '', end]) + template.split(end)[1]
    return {'README.md':readme, 'CONTRIBUTIONS.md':'\n'.join(history + tested) + '\n'}



def check(db, rendered=True):
    paths_seen = set()
    records = db['messages']
    require(records, 'empty archive')
    expected = {k:r.copy() for k,r in records.items()}
    group(expected)
    for ident, r in records.items():
        require(expected[ident]['path'] == r['path'] and expected[ident]['revision'] == r['revision']
                and r['path'] not in paths_seen, 'bad path')
        paths_seen.add(r['path'])
        raw = safe(r['path']).read_bytes()
        parsed = parse(raw)
        require(parsed and parsed['id'] == ident and all(
            r[k] == v for k,v in parsed.items() if k not in ('status','evidence')), f'bad archive {ident}')
        for e in [*r['evidence'], *r.get('previous', {}).values()]:
            branch = e['branch']
            require(e['url'] == commit_url(e['tree'], e['sha']) and
                    (branch == 'master' if e['tree'] == MAIN else
                     all(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', part)
                         and '..' not in part and not part.endswith(('.', '.lock'))
                         for part in branch.split('/')))
                    and (not e['release'] or (e['tree']==MAIN and re.fullmatch(r'v\d+\.\d+', e['release']))),
                    'invalid commit evidence')
        require(r['status'] == evidence_status(r), f'inconsistent state {ident}')
    for sha, t in db['tested'].items():
        require(t['url'] == commit_url(MAIN,sha) and
                (not t['release'] or re.fullmatch(r'v\d+\.\d+', t['release'])), 'bad Tested-by evidence')
    require(json.loads(safe(INDEX).read_bytes()) == db, 'index does not match archive')
    for folder, files in [('patches',paths_seen), ('data',{INDEX})]:
        actual = {str(safe(p)) for p in safe(folder).rglob('*') if p.is_symlink() or not p.is_dir()}
        require(actual == files, f'{folder} files do not match index')
    if rendered:
        for path, content in documents(db).items():
            require(safe(path).read_bytes() == content.encode(), 'rerun render for ' + path)


def report(before, records):
    review = sorted(set(REVIEW))
    write('.cache/review.tsv', ''.join(f'{i}\t{why}\n' for i,why in review))
    added = sorted(records.keys() - before.keys())
    changed = sorted(i for i in before if records[i]['status'] != before[i])
    missing = [(i, why) for i, why in review if why == 'absent from current search, retained']
    summary = (f'Added {len(added)}, status changes {len(changed)}, '
               f'missing {len(missing)}, review {len(review)}, errors {len(ERRORS)}')
    print(summary)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            print(summary, file=f)
            for i in added:
                print('- Added ' + esc(records[i]['path']), file=f)
            for i in changed:
                print(f"- {esc(records[i]['path'])} {before[i]} -> {records[i]['status']}", file=f)
            for i, _ in missing:
                print('- Missing ' + esc(i) + ' (retained)', file=f)
            for i, why in review:
                if (i, why) not in missing:
                    print('- Review ' + esc(i + ' ' + why), file=f)


def main():
    os.chdir(ROOT)
    ap = argparse.ArgumentParser()
    ap.add_argument('command', choices=['sync','status','render','check','update'])
    ap.add_argument('--full', action='store_true', help='scan all dates (also the daily default)')
    ap.add_argument('--task', default='.git/archive-task.md')
    ap.add_argument('--mid', action='append', default=[], type=mid)
    args = ap.parse_args()
    path = safe(INDEX)
    db = json.loads(path.read_text()) if path.exists() else {'messages':{}, 'tested':{}}
    before = {i:r['status'] for i,r in db['messages'].items()}
    if before:
        check(db, False)
    steps = ['sync','status','render','check'] if args.command == 'update' else [args.command]
    for step in steps:
        print(step, flush=True)
        if step == 'sync':
            sync(db, args)
        elif step == 'status':
            status(db)
        elif step == 'render':
            for name, content in documents(db).items():
                write(name, content)
        else:
            check(db)
        if step in ('sync','status'):
            write(INDEX, json.dumps(db, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    if 'sync' in steps or 'status' in steps:
        report(before, db['messages'])
    for error in ERRORS:
        print('Retry:', error, file=sys.stderr)
    return int(bool(ERRORS))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
        sys.exit(f'Archive failed: {exc}')
