#!/usr/bin/env python3
"""Probe 5: find series-list pagination params + inspect episode list fields. No audio."""
import json
import time
from pathlib import Path

import requests

BASE = "https://oshoworld.com"
LIST = "/api/server/audio/series-home/hindi"
ADHYATAM_ID = "663b2999642f72069a88a48c"
OUT = Path("probe_output")
OUT.mkdir(exist_ok=True)

session = requests.Session()
session.headers.update(
    {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"}
)


def get_json(path):
    try:
        r = session.get(BASE + path, timeout=30)
        time.sleep(0.7)
        if r.status_code != 200:
            return None, r.status_code
        return r.json(), 200
    except (requests.RequestException, ValueError) as e:
        return None, str(e)[:60]


def main():
    base, _ = get_json(LIST)
    base_slugs = [x["slug"] for x in base["items"]]
    print(f"baseline: {len(base_slugs)} items, first={base_slugs[0]}, total={base['total']}\n")

    tries = [
        "page=2", "pageNo=2", "pageNumber=2", "pageNum=2", "p=2", "currentPage=2",
        "skip=16", "offset=16", "start=16", "from=16",
        "limit=200", "perPage=200", "per_page=200", "pageSize=200", "size=200", "count=200",
        "page=2&limit=16", "page=2&perPage=16", "page=2&pageSize=16",
        "letter=B", "alphabet=B", "char=B", "startsWith=B", "alpha=B", "search=Bhakti",
        "keyword=Bhakti", "q=Bhakti", "sort=title&page=2",
    ]
    print(f"{'params':24} {'status':>6} {'items':>5}  first slug  [differs?]")
    hits = []
    for t in tries:
        d, st = get_json(f"{LIST}?{t}")
        if d and isinstance(d.get("items"), list):
            slugs = [x["slug"] for x in d["items"]]
            differs = slugs != base_slugs
            print(f"{t:24} {st:>6} {len(slugs):>5}  {slugs[0] if slugs else '-'}  [{'YES' if differs else 'no'}]")
            if differs:
                hits.append(t)
        else:
            print(f"{t:24} {str(st):>6}")
    print("\nParams that changed the result:", hits if hits else "NONE")

    # ---- Episode list fields ----
    d, st = get_json(f"/api/server/audio/get-all-audios-list/{ADHYATAM_ID}")
    print("\nget-all-audios-list:", st, type(d).__name__)
    if isinstance(d, list) and d:
        print("fields in first item:", list(d[0].keys()))
        print("first item:", json.dumps(d[0], ensure_ascii=False)[:400])
        (OUT / "all_audios_list_sample.json").write_text(
            json.dumps(d[:2], ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ---- English series list ----
    d, st = get_json("/api/server/audio/series-home/english")
    if d:
        print(f"\nenglish series list: status {st}, total={d.get('total')}, items={len(d.get('items', []))}")
    else:
        print("\nenglish series list: failed", st)


if __name__ == "__main__":
    main()
