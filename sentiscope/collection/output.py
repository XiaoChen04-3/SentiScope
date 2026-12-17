"""Per-page local SQLite storage and atomic progress reports."""
import json
from sentiscope.storage import save_collection_page, save_collection_rows


def save_report(folder, report):
    temp = folder / "report.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(folder / "report.json")


def append_rows(folder, code, rows, *, page_info=None):
    if not rows:
        return
    save_collection_rows(folder, code, rows, kind="post", source="xueqiu")
    if page_info is not None:
        save_collection_page(folder, code, page_info)
