import json
import gzip
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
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
        with patch.object(a,'run',return_value=b'<!DOCTYPE html>verify\n'):
            with self.assertRaises(RuntimeError):
                a.search('x')


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir,os.getcwd())
        os.chdir(tmp.name)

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
