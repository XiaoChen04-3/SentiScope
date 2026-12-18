"""Offline report contract and opt-in browser launch."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentiscope.cli import main
from sentiscope.reporting.report import render


class ReportTests(unittest.TestCase):
    def test_portable_report(self):
        text = "</script><script>alert(1)</script>"
        row = dict(symbol="BK0088", message_id="10", message_type="post",
                   published_at="2026-12-12T20:00:00+08:00",
                   text=text, sentiment="混合", action="无")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            page = render([row], folder, folder).read_text("utf8")
            self.assertNotIn(text, page)
            self.assertNotIn("script src=", page)
            payload = json.loads(page.split('id="data">')[1].split('</script>')[0])
            self.assertEqual(payload["messages"][0]["text"], text)
            self.assertIsNone(payload["overall"]["S"])
            self.assertEqual(payload["overall"]["mixed"], 1)
            self.assertIn('<dialog id="drawer"', page)

    def test_open_optional(self):
        with tempfile.TemporaryDirectory() as tmp, patch("webbrowser.open") as show:
            folder = Path(tmp)
            source = folder/'source'
            source.mkdir()
            args = ["sentiscope", "BK0088", "--resume", str(source), "--offline"]
            (source / "messages.jsonl").write_text(json.dumps(dict(
                symbol="BK0088", message_id="1", message_type="post", root_id="1",
                text="demo", published_at="2026-12-12T08:30:00+08:00")), "utf8")
            previous = Path.cwd()
            os.chdir(folder)
            try:
                with patch("sys.argv", args):
                    main()
                    show.assert_not_called()
                with patch("sys.argv", args+["--open"]):
                    main()
            finally:
                os.chdir(previous)
            pages = list(folder.glob('replay-*/index.html'))
            self.assertEqual(len(pages), 2)
            self.assertIn(show.call_args.args[0], [p.resolve().as_uri() for p in pages])
            self.assertFalse((folder/'index.html').exists())
