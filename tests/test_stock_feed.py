"""Offline checks. No network, account or real user records required."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sentiscope.collection.feed import run


class FeedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.args = SimpleNamespace(stock=["SH601166"], page=1, pages=3, count=10,
                                    login=True, login_timeout=10, out=Path(tmp.name))
        self.ctx = Mock()
        self.ctx.new_page.return_value.goto.return_value.status = 200
        self.ctx.new_page.return_value.context = self.ctx
        self.ok = [{"name":"xq_is_login","value":"1"}]
        self.ctx.cookies.return_value = self.ok
        for target in ("sentiscope.collection.session.time.sleep","sentiscope.collection.feed.open_stock","sentiscope.collection.feed.Client"):
            p = patch(target)
            self.addCleanup(p.stop)
            self.mock = p.start()
        self.fetch = self.mock.return_value.get
        self.fetch.side_effect = self.response

    @staticmethod
    def response(path, q):
        n = q["page"]
        return dict(key=q["symbol"],page=n,maxPage=100,
                    list=[dict(id=n,created_at=1700000000000-n,text="test")])

    def report(self):
        return json.loads(next(self.args.out.glob("*/report.json")).read_text("utf8"))

    def test_auto_start_and_batch(self):
        self.ctx.cookies.side_effect = [[],self.ok]+[self.ok]*6
        self.args.stock += ["SH601166","SZ300750"]
        with patch("builtins.input",side_effect=AssertionError):
            run(self.ctx,self.args)
        self.assertEqual(self.fetch.call_count,6)
        self.assertEqual(self.ctx.new_page.call_count,2)
        self.assertEqual(len(list(self.args.out.glob("*/*.csv"))),2)
        for f in self.args.out.glob("*/*.csv"):
            with f.open(encoding="utf-8-sig") as stream:
                self.assertEqual([x["id"] for x in csv.DictReader(stream)],["1","2","3"])
            self.assertEqual(len(f.with_suffix(".jsonl").read_text("utf8").splitlines()),3)

    def test_author_metadata(self):
        from sentiscope.analysis.sentiment import post, payload
        from sentiscope.messages import read

        def response(path, q):
            data = self.response(path, q)
            data['list'][0]['user'] = dict(
                id=12345, verified=True, verified_type=1,
                followers_count=10001, verified_description='测试机构官方账号',
            )
            return data

        self.fetch.side_effect = response
        with patch.dict('os.environ', EFUNDS_AUTHOR_KEY=''):
            run(self.ctx, self.args)
        rows = [post(x) for x in read(next(self.args.out.glob('*/*.jsonl')))]
        self.assertEqual(len({r['author_key'] for r in rows}), 1)
        self.assertEqual(len(rows[0]['author_key']), 64)
        self.assertEqual(rows[0]['followers_count'], 10001)
        self.assertEqual(rows[0]['official_marker'], '官方账号')
        self.assertNotIn('测试机构', str(rows))
        self.assertNotIn(rows[0]['author_key'], str(payload(rows[0], {})))
        self.assertNotIn('10001', str(payload(rows[0], {})))

    def test_expired(self):
        self.ctx.cookies.side_effect = [self.ok,self.ok,[]]
        with self.assertRaisesRegex(ValueError,"失效"):
            run(self.ctx,self.args)
        self.assertEqual(self.report()["exported"],1)
        self.assertEqual(self.fetch.call_count,1)

    def test_timeout(self):
        self.ctx.cookies.return_value=[]
        with patch("sentiscope.collection.session.time.monotonic",side_effect=[0,11]):
            with self.assertRaisesRegex(ValueError,"超时"):
                run(self.ctx,self.args)
        self.fetch.assert_not_called()

    def test_duplicate(self):
        self.fetch.side_effect=lambda path,q:dict(key=q["symbol"],page=q["page"],
            list=[dict(id=1,created_at=1700000000000,text="test")])
        with self.assertRaisesRegex(ValueError,"重复"):
            run(self.ctx,self.args)
        self.assertEqual(self.report()["exported"],1)

    def test_wrong_page(self):
        self.fetch.side_effect = [self.response("",dict(symbol="SH601166",page=1)),
                                  dict(key="",page=1,list=[])]
        with self.assertRaisesRegex(ValueError,"无法确认"):
            run(self.ctx,self.args)
        self.assertEqual(self.report()["last_requested_page"],2)
        self.assertEqual(self.report()["exported"],1)

    def test_limit_caps_exported_rows(self):
        self.args.limit = 2
        self.args.pages = 5
        self.fetch.side_effect = lambda path, q: dict(
            key=q["symbol"], page=q["page"], maxPage=10,
            list=[dict(id=q["page"] * 10 + i, created_at=1700000000000 - i, text="test")
                  for i in range(3)]
        )
        run(self.ctx, self.args)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.report()["exported"], 2)
        self.assertEqual(len(next(self.args.out.glob("*/*.jsonl")).read_text("utf8").splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
