"""Merge the FirstLot database export into data.json.

Usage: python3 update.py IPOS_FILE FEED_FILE
Each file holds one JSON object per line: {"id": ..., "data": {...}}.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

BLANK = {"board": "Mainboard", "open": None, "close": None, "allotment": None,
         "listing": None, "min": None, "max": None, "lot": None, "sizeCr": None,
         "gmp": None, "gmpPct": None, "subs": {}}


def rows(path):
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("{"):
            row = json.loads(line)
            if isinstance(row.get("data"), dict):
                out.append(row)
    return out


def main(ipos_file, feed_file):
    target = Path(__file__).with_name("data.json")
    old = json.loads(target.read_text(encoding="utf-8"))
    docs, feed = rows(ipos_file), rows(feed_file)
    if not docs or len(feed) != 1 or "at" not in feed[0]["data"]:
        sys.exit("Export is empty or incomplete; data.json left as it is.")
    feed = feed[0]["data"]
    if datetime.fromisoformat(feed["at"]) < datetime.fromisoformat(old["at"]):
        sys.exit("Export is older than data.json; nothing changed.")
    ipos = {i["slug"]: i for i in old["ipos"]}
    for d in docs:
        ipos[d["id"]] = {**BLANK, **ipos.get(d["id"], {}), **d["data"], "slug": d["id"]}
    new = {**old, "at": feed["at"], "sources": feed.get("sources", old.get("sources")),
           "ipos": list(ipos.values())}
    if new == old:
        print("No change.")
        return
    target.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"data.json updated to {new['at']}, {len(ipos)} IPOs.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
