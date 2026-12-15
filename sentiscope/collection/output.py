"""Per-page local exports and atomic progress reports."""
import csv
import json
from sentiscope.collection.xueqiu import safe_csv


def save_report(folder, report):
    temp = folder / "report.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(folder / "report.json")


def append_rows(folder, code, rows):
    if not rows:
        return
    with (folder/f"{code}.csv").open("a", encoding="utf-8-sig", newline="") as cf, \
         (folder/f"{code}.jsonl").open("a", encoding="utf-8") as jf:
        writer = csv.writer(cf)
        if not cf.tell():
            writer.writerow(rows[0].keys())
        for row in rows:
            writer.writerow(map(safe_csv, row.values()))
            jf.write(json.dumps(row, ensure_ascii=False)+"\n")
