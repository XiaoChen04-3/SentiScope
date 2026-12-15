"""Offline report contract and opt-in browser launch."""
import json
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
            args = ["sentiscope", "BK0088", "--resume", tmp, "--offline"]
            (folder / "messages.jsonl").write_text(json.dumps(dict(
                symbol="BK0088", message_id="1", message_type="post", root_id="1",
                text="demo", published_at="2026-12-12T08:30:00+08:00")), "utf8")
            with patch("sys.argv", args):
                main()
                show.assert_not_called()
            with patch("sys.argv", args+["--open"]):
                main()
            show.assert_called_once_with((folder / "index.html").resolve().as_uri())
