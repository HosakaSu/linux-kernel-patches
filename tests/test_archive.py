import gzip
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import archive as a

DIFF = b"""diff --git a/drivers/foo.c b/drivers/foo.c
index 3367afd..3e75765 100644
--- a/drivers/foo.c
+++ b/drivers/foo.c
@@ -1 +1 @@
-old
+new
"""


def mail(subject='[PATCH] foo', sender=a.EMAILS[0], extra='', body=b'', ident='Ab+c/d%@example.org'):
    return (f'From: Liu <{sender}>\nTo: linux-kernel@vger.kernel.org\n'
            f'Message-ID: <{ident}>\nDate: Fri, 1 May 2026 10:00:00 +0800\n'
            f'Subject: {subject}\n{extra}\n').encode() + body + b'Explain.\n\n---\n' + DIFF


class MailTests(unittest.TestCase):
    def test_direct_resend(self):
        r = a.parse(mail('[RFC PATCH RESEND v2 1/3] foo'))
        self.assertEqual((r['version'],r['number'],r['total'],r['resend']), (2,1,3,True))
        self.assertEqual(r['lore'], a.LORE + 'Ab%2Bc%2Fd%25@example.org/')
        self.assertEqual(r['patch_id'],a.patch_id(DIFF))
        self.assertEqual(a.linked('Link: ' + r['lore']), {r['id']})
        self.assertEqual(a.linked('Link: https://patch.msgid.link/' + r['id']),{r['id']})

    def test_relay_and_forward(self):
        user = a.EMAILS[1]
        inner = f'From: Liu <{user}>\n\n'.encode()
        relay = next(k for k,v in a.RELAYS.items() if v==user)
        r = a.parse(mail(sender=relay,extra=f'Reply-To: {user}\n',body=inner))
        self.assertEqual((r['via'],r['author']),('relay',user))
        self.assertIsNone(a.parse(mail(sender='someone@example.org',body=inner)))
        self.assertTrue(a.parse(mail(body=b'From: Someone <other@example.org>\n\n'))['delegated'])
        self.assertIsNone(a.parse(mail('Re: [PATCH] foo')))
        self.assertIsNone(a.parse(mail('[PATCH 6.6 1/3] foo')))
        self.assertIsNone(a.parse(mail().replace(DIFF,b'> ' + DIFF.replace(b'\n',b'\n> '))))

    def test_attachment(self):
        raw = mail(extra='MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=abc\n')
        raw = raw.split(b'Explain.')[0] + (b'--abc\nContent-Type: text/plain\n\nSee patch\n'
                b'--abc\nContent-Type: text/x-patch\nContent-Disposition: attachment; filename=a.patch\n\n'
                + DIFF + b'\n--abc--\n')
        self.assertEqual(a.parse(raw)['patch_id'], a.patch_id(DIFF))

    def test_revision_ambiguity(self):
        one = a.parse(mail())
        two = a.parse(mail('[PATCH v2] foo',ident='two@example.org'))
        args = ([one,two],one['author'])
        self.assertIsNone(a.match(*args,'',DIFF)[0])
        self.assertEqual(a.match(*args,'Link: '+two['lore'],DIFF)[0],two)
        self.assertIsNone(a.match(*args,'Fixes: '+two['lore'],DIFF)[0])
        self.assertIsNone(a.match([two],'other@example.org','',DIFF)[0])
        self.assertEqual(a.match([two],two['author'],'',DIFF)[0],two)

    def test_partial(self):
        rows = [dict(number=1,total=2,status='Released'),dict(number=2,total=2,status='Submitted')]
        self.assertEqual(a.aggregate(rows),('1/2','Partial'))
        self.assertEqual(a.aggregate(rows[:1]),('1/2','Needs verification'))

    def test_resend_batches(self):
        rows = {}
        for i in range(2):
            for number in range(3):
                ident = f'{i}-{number}@example.org'
                raw = mail(f'[PATCH RESEND {number}/2] example', ident=ident,
                           extra=f'In-Reply-To: <{i}-0@example.org>\n' if number else '')
                rows[ident] = a.parse(raw if number else raw.split(DIFF)[0])
                rows[ident]['series'] = 'test/example'
        a.group(rows)
        self.assertEqual(len({r['path'] for r in rows.values()}), 6)
        self.assertIn('/resend-2/0002-', rows['1-2@example.org']['path'])

    def test_missing_and_conflicting_copy(self):
        args = type('Args',(),dict(task='missing',mid=[]))
        with patch.object(a,'search',return_value=[mail(), mail().replace(b'+new',b'+different')]):
            with self.assertRaisesRegex(ValueError, 'conflicting Message-ID'):
                a.sync(dict(messages={}),args)

    def test_mbox(self):
        data = gzip.compress(b'From mboxrd@z Thu Jan  1 00:00:00 1970\n' + mail() + b'>From inside\n')
        self.assertEqual(a.unpack(data),[mail()+b'From inside\n'])
        with self.assertRaises(EOFError):
            a.unpack(data[:-3])

    @patch('scripts.archive.time.sleep')
    def test_timeout_and_html(self, sleep):
        with patch.object(a,'run',side_effect=subprocess.TimeoutExpired('curl',60)) as run:
            with self.assertRaises(RuntimeError):
                a.search('x')
            self.assertEqual(run.call_count,3)
        for response in (b'<!DOCTYPE html>verify\n200', b'bad gateway502', b'not found404',
                         b'\x1f\x8bgarbage200', gzip.compress(mail())[:-4] + b'200'):
            with self.subTest(response=response[:10]), patch.object(a,'run',return_value=response):
                with self.assertRaises(RuntimeError):
                    a.search('x')
        with patch.object(a, 'run', return_value=b'No results found\n404') as run:
            self.assertEqual(a.search('f:unknown'), [])
            self.assertEqual(run.call_count, 1)
            with self.assertRaises(RuntimeError):
                a.fetch(a.lore('missing@example.org') + 'raw', raw=True)


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir,os.getcwd())
        os.chdir(tmp.name)
        self.enterContext(patch.object(a, 'ERRORS', []))
        self.enterContext(patch.object(a, 'REVIEW', []))
        self.db = dict(messages={}, tested={})
        self.args = SimpleNamespace(task='missing', mid=[])

    def test_malformed_candidates_and_empty_relays(self):
        invalid = [mail(ident='bad'), mail().replace(b'Message-ID:', b'X-Ignored:'),
                   mail('[PATCH 2/1] foo', ident='number@example.org'),
                   mail(ident='date@example.org').replace(b'1 May', b'99 May')]
        sep = b'From mboxrd@z Thu Jan  1 00:00:00 1970\n'
        packed = gzip.compress(b''.join(sep + b for b in [*invalid, mail()]))
        with patch.object(a, 'search', side_effect=lambda q: a.unpack(packed)
                          if q == 'f:' + a.EMAILS[0] else []) as query:
            a.sync(self.db, self.args)
        for relay in a.RELAYS:
            query.assert_any_call('f:' + relay)
        self.assertFalse(a.ERRORS)
        self.assertEqual(list(self.db['messages']), ['Ab+c/d%@example.org'])
        self.assertCountEqual([why for _,why in a.REVIEW],
                              ['invalid Message-ID'] * 2 + ['invalid numbering', 'invalid Date'])
        with patch.object(a, 'search', side_effect=lambda q: [mail()] if q in a.CONFIG['search'] else []):
            a.sync(self.db, self.args)
        self.assertTrue(any('empty primary' in e for e in a.ERRORS))

    def test_summary(self):
        before = {'changed': 'Submitted', 'absent@example.org': 'Submitted'}
        rows = {'changed': dict(path='old.patch', status='Applied'),
                'absent@example.org': dict(path='absent.patch', status='Submitted'),
                'new': dict(path='0000-cover.eml', status='Cover')}
        a.REVIEW.extend([('absent@example.org', 'absent from current search, retained'),
                         ('<untrusted>', 'inspect format')])
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY='summary'):
            a.report(before, rows)
        text = Path('summary').read_text()
        for part in ('Added 0000-cover.eml', 'old.patch Submitted -> Applied',
                     'Missing absent@example.org', 'Review &lt;untrusted&gt; inspect format'):
            self.assertIn(part, text)

    def test_document_order_and_spacing(self):
        with patch.object(a, 'search', return_value=[mail('[PATCH] earlier'),
                                                     mail('[PATCH] later', ident='later@example.org')]):
            a.sync(self.db, self.args)
        rows = self.db['messages']
        earlier = rows['Ab+c/d%@example.org']
        earlier['date'] = '2026-05-02T01:00:00+08:00'
        rows['later@example.org']['date'] = '2026-05-01T22:00:00-04:00'
        earlier['evidence'] = [dict(tree=a.MAIN, branch='master', sha=str(i)*40,
                                    method='link', release=v)
                               for i,v in enumerate([None, 'v7.10', 'v7.9'])]
        docs = a.documents(self.db)
        for text in docs.values():
            self.assertLess(text.index('later'), text.index('earlier'))
        self.assertIn('v7.9, v7.10', docs['README.md'])
        self.assertNotIn(' <br>', docs['CONTRIBUTIONS.md'])

    def test_release(self):
        a.run('git','init','-q',a.DB)
        def commit(subject):
            a.git('-c','user.email=a@example.org','-c','user.name=Author',
                  'commit','-qm',subject,'--allow-empty')
            return a.git('rev-parse','HEAD')
        commit('base')
        a.git('tag','v7.9')
        sha = commit('patch')
        a.git('tag','v7.9.1')
        a.git('tag','v7.10-rc1')
        a.git('tag','v7.10',commit('release'))
        tags = a.releases(a.git('show-ref','--tags'))
        self.assertEqual([t for t,_ in tags],['v7.9','v7.10'])
        self.assertEqual(a.first_release(sha,tags),'v7.10')
        self.assertIsNone(a.first_release(sha,tags[1:]))
        self.assertIsNone(a.first_release(commit('new'),tags))

    def test_repeat_and_corruption(self):
        db = dict(messages={},tested={})
        args = type('Args',(),dict(task='missing',mid=[]))
        with patch.object(a,'search',return_value=[mail(),mail(ident='other@example.org')]):
            for _ in range(2):
                a.sync(db,args)
                a.write(a.INDEX,json.dumps(db))
                docs = a.documents(db)
                for name,content in docs.items():
                    a.write(name,content)
                a.check(db)
                self.assertEqual(docs,a.documents(db))
        self.assertEqual(len(db['messages']),2)
        p = Path(next(iter(db['messages'].values()))['path'])
        p.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            a.check(db)

    def test_symlink(self):
        Path('link').symlink_to('target')
        with self.assertRaises(ValueError):
            a.write('link/out','bad')
        with self.assertRaises(ValueError):
            a.write('../out','bad')


class TrackingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.enterContext(patch.object(a, 'ERRORS', []))
        self.enterContext(patch.object(a, 'REVIEW', []))
        self.tree = 'mkl/linux-can-next'
        self.enterContext(patch.dict(a.CONFIG, branches={self.tree: ['main']},
                                     optional_branches={self.tree: ['topic']}))
        self.db = dict(messages={}, tested={})
        self.args = SimpleNamespace(task='missing', mid=[])
        with patch.object(a, 'search', return_value=[mail()]):
            a.sync(self.db, self.args)
        self.row = next(iter(self.db['messages'].values()))

        a.run('git', 'init', '-q', a.DB)
        a.git('remote', 'add', 'torvalds', a.GH + '.git')
        path = Path(a.DB) / 'drivers/foo.c'
        path.parent.mkdir()
        def commit(content, author, subject):
            path.write_text(content)
            a.git('add', 'drivers/foo.c')
            a.git('-c', 'user.name=Author', '-c', 'user.email=' + author, 'commit', '-qm', subject)
            return a.git('rev-parse', 'HEAD')
        self.base = commit('old\n', 'other@example.org',
                           'base\n\nTested-by: Liu <' + a.EMAILS[1].upper() + '>')
        self.sha = commit('new\n', a.EMAILS[0].upper(), 'patch')
        self.master = self.base
        self.topic = self.sha
        self.enterContext(patch.object(a, 'remote_refs', side_effect=self.remote))

    def remote(self, *args):
        if '--tags' in args:
            return f'{self.base} refs/tags/v7.9\n{self.sha} refs/tags/v7.10'
        if a.GH + '.git' in args:
            return f'{self.master} refs/heads/master'
        if self.topic == 'offline':
            raise subprocess.TimeoutExpired('ls-remote', 60)
        refs = f'{self.base} refs/heads/main'
        if self.topic and 'refs/heads/topic' in args:
            refs += f'\n{self.topic} refs/heads/topic'
        return refs

    def track(self):
        a.ERRORS.clear()
        a.REVIEW.clear()
        a.status(self.db)
        a.write(a.INDEX, json.dumps(self.db))
        a.check(self.db, False)
        return self.row['status']

    def test_topic_deletion_and_failure(self):
        self.assertEqual(self.track(), 'Applied')
        self.assertIn(self.base, self.db['tested'])
        self.topic = 'offline'
        self.assertEqual(self.track(), 'Applied')
        self.assertTrue(a.ERRORS)
        self.topic = None
        self.assertEqual(self.track(), 'Needs verification')
        self.assertFalse(a.ERRORS)
        self.assertIn(self.sha, self.row['previous'])
        self.assertFalse(self.row['evidence'])
        self.assertTrue(any('ref changed' in why for _, why in a.REVIEW))

    @patch('scripts.archive.time.sleep')
    def test_mirror_lag_requires_canonical_tip(self, sleep):
        with patch.object(a, 'git') as fetch, patch.object(a, 'exists') as exists:
            exists.side_effect = lambda sha: sha == self.base or fetch.call_count >= 2
            tips = a.refs(self.tree, ['main'], '2026-01-01')
            self.assertEqual(tips[self.tree, 'topic'], self.sha)
            self.assertEqual(fetch.call_count, 2)
            sleep.assert_called_once()
            exists.side_effect = lambda sha: sha == self.base
            with patch.object(a, 'fetch_gap') as gap, self.assertRaisesRegex(ValueError, 'mirror lag'):
                a.refs(self.tree, ['main'], '2026-01-01')
            gap.assert_called_once_with(self.tree, 'topic', self.sha)

    def test_canonical_git_pack(self):
        pack = a.run('git', '-C', a.DB, 'pack-objects', '--stdout', '--revs',
                     data=f'{self.sha}\n^{self.base}\n'.encode())
        response = b'000dpackfile\n' + f'{len(pack)+5:04x}'.encode() + b'\x01' + pack + b'0000'
        ref = 'refs/archive/' + self.tree + '/topic'
        a.git('update-ref', ref, self.base)
        run = a.run
        def transport(*args, **kwargs):
            if args[0] != 'curl':
                return run(*args, **kwargs)
            self.assertIn(b'want ' + self.sha.encode(), kwargs['data'])
            self.assertIn(b'have ' + self.base.encode(), kwargs['data'])
            return response
        with patch.object(a, 'run', side_effect=transport):
            intact = response
            for response in (b'<html>', intact[:-6], intact.replace(b'\x01PACK', b'\x03PACK')):
                with self.assertRaises(ValueError):
                    a.fetch_gap(self.tree, 'topic', self.sha)
                self.assertEqual(a.git('rev-parse', ref), self.base)
            response = intact
            a.fetch_gap(self.tree, 'topic', self.sha)
            self.assertEqual(a.git('rev-parse', ref), self.sha)

    def test_revalidated_link_keeps_verified_patch_id(self):
        with patch.object(a, 'match', return_value=(self.row, 'Message-ID + patch-id')):
            self.assertEqual(self.track(), 'Applied')
        with patch.object(a, 'match', return_value=(self.row, 'Message-ID + paths + edits')):
            self.assertEqual(self.track(), 'Applied')
        self.assertEqual(self.row['evidence'][0]['method'], 'Message-ID + patch-id')

    def test_topic_removed_from_config(self):
        self.assertEqual(self.track(), 'Applied')
        a.CONFIG['optional_branches'] = {}
        a.check(self.db, False)
        self.assertEqual(self.track(), 'Needs verification')
        self.assertFalse(a.ERRORS)
        self.row['previous'][self.sha]['branch'] = '../unsafe'
        with self.assertRaisesRegex(ValueError, 'invalid commit evidence'):
            a.check(self.db, False)

    def test_mainline_supersedes_topic(self):
        self.assertEqual(self.track(), 'Applied')
        self.master = self.sha
        self.topic = self.base
        self.assertEqual(self.track(), 'Released')
        self.assertEqual([e['tree'] for e in self.row['evidence']], [a.MAIN])
        self.assertFalse(a.REVIEW)
        self.topic = None
        self.assertEqual(self.track(), 'Released')
        self.assertFalse(a.REVIEW or a.ERRORS)

    def test_lost_unique_match(self):
        self.master = self.sha
        self.assertEqual(self.track(), 'Released')
        self.assertEqual(self.row['evidence'][0]['method'], 'unique stable patch-id')
        resend = mail('[PATCH RESEND] foo', ident='resend@example.org')
        with patch.object(a, 'search', return_value=[mail(), resend]):
            a.sync(self.db, self.args)
        self.assertEqual(self.track(), 'Needs verification')
        self.assertFalse(self.row['evidence'])
        self.assertEqual(self.row['previous'][self.sha]['release'], 'v7.10')
        self.assertIn((self.sha, 'shared patch-id'), a.REVIEW)
        self.assertEqual(self.db['messages']['resend@example.org']['status'], 'Submitted')
