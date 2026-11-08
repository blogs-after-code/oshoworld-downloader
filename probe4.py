#!/usr/bin/env python3
"""Probe 4: test likely API endpoints. Downloads NO audio."""
import json
import time
from pathlib import Path

import requests

BASE = "https://oshoworld.com"
ADHYATAM_ID = "663b2999642f72069a88a48c"  # series _id from earlier JSON (17 episodes)
OUT = Path("probe_output")
OUT.mkdir(exist_ok=True)

CANDIDATES = [
    ("series list p1", "/api/server/audio/series-home/hindi?page=1"),
    ("series list p2", "/api/server/audio/series-home/hindi?page=2"),
    ("series list bare", "/api/server/audio/series-home/hindi"),
    ("all audios of Adhyatam", f"/api/server/audio/get-all-audios-list/{ADHYATAM_ID}"),
]

session = requests.Session()
session.headers.update(
    {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"}
)


def slug_lists(obj, path="", out=None):
    """Find every list of dicts that have a 'slug' key."""
    if out is None:
        out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            slug_lists(v, f"{path}.{k}" if path else k, out)
    elif isinstance(obj, list):
        if obj and isinstance(obj[0], dict) and "slug" in obj[0]:
            out.append((path, [x.get("slug") for x in obj if isinstance(x, dict)]))
        for i, v in enumerate(obj[:1]):
            slug_lists(v, f"{path}[0]", out)
    return out


def main():
    first_slugs = {}
    for i, (label, path) in enumerate(CANDIDATES):
        url = BASE + path
        print(f"\n=== {label}: {url}")
        try:
            r = session.get(url, timeout=30)
        except requests.RequestException as e:
            print("  request failed:", e)
            continue
        finally:
            time.sleep(1.0)
        print("  status:", r.status_code, "| content-type:", r.headers.get("Content-Type"))
        try:
            data = r.json()
        except ValueError:
            print("  not JSON. First 150 chars:", r.text[:150].replace("\n", " "))
            continue
        (OUT / f"api_{i}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if isinstance(data, dict):
            print("  top-level keys:", list(data.keys())[:10])
        found = slug_lists(data)
        if not found:
            print("  no list of items with 'slug' found (see probe_output/api_%d.json)" % i)
        for p, slugs in found:
            print(f"  list at '{p}': {len(slugs)} items; first: {slugs[:3]}")
            first_slugs.setdefault(label, slugs)

    a, b = first_slugs.get("series list p1"), first_slugs.get("series list p2")
    if a and b:
        print("\npage 2 differs from page 1:", a != b)


if __name__ == "__main__":
    main()
