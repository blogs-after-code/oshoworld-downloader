#!/usr/bin/env python3
"""Probe 2: JSON structure of oshoworld.com. Downloads NO audio."""
import json
import re
import time
from pathlib import Path

import requests

BASE = "https://oshoworld.com"
FALLBACK_BUILD = "oae6oV2EY3UaGMuWKOyIB"
SERIES_SLUG = "adhyatam-upanishad-by-osho-1-17"
OUT = Path("probe_output")
OUT.mkdir(exist_ok=True)

session = requests.Session()
session.headers.update(
    {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"}
)


def get(url, **kw):
    for attempt in range(1, 4):
        try:
            r = session.get(url, timeout=30, **kw)
            time.sleep(1.0)
            return r
        except requests.RequestException as e:
            print(f"  [retry {attempt}/3] {e}")
            time.sleep(3)
    return None


def get_build_id():
    r = get(f"{BASE}/audio-hindi-home")
    if r is not None and r.status_code == 200:
        m = re.search(r'"buildId"\s*:\s*"([^"]+)"', r.text)
        if m:
            return m.group(1)
    print("Could not read buildId, using fallback.")
    return FALLBACK_BUILD


def fetch_json(build, path):
    """path like 'adhyatam-upanishad-11.json?index=adhyatam-upanishad-11'"""
    r = get(f"{BASE}/_next/data/{build}/{path}")
    if r is None:
        return None, "no response"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    try:
        return r.json(), "ok"
    except ValueError:
        return None, "not JSON"


def summarize(obj, path="", depth=0, out=None, max_depth=7):
    """Compact outline of a JSON structure (first list item only)."""
    if out is None:
        out = []
    if depth > max_depth:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "headerUrls":  # menu noise
                continue
            summarize(v, f"{path}.{k}" if path else k, depth + 1, out, max_depth)
    elif isinstance(obj, list):
        out.append(f"{path}[]  list, len={len(obj)}")
        if obj:
            summarize(obj[0], path + "[0]", depth + 1, out, max_depth)
    else:
        out.append(f"{path} = {type(obj).__name__}: {str(obj)[:70]!r}")
    return out


def find_audio(obj, found=None):
    """Collect every string value that looks like an audio file path."""
    if found is None:
        found = []
    if isinstance(obj, dict):
        for v in obj.values():
            find_audio(v, found)
    elif isinstance(obj, list):
        for v in obj:
            find_audio(v, found)
    elif isinstance(obj, str) and re.search(r"\.(mp3|m4a|wav)(\?|$)", obj, re.I):
        found.append(obj)
    return found


def remote_size(url):
    r = get(url, headers={"Range": "bytes=0-0"}, stream=True)
    if r is None:
        return None, "no response"
    cr = r.headers.get("Content-Range", "")
    r.close()
    m = re.search(r"/(\d+)$", cr)
    return (int(m.group(1)) if m else None), r.status_code


def dump(name, data):
    (OUT / f"json_{name}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = summarize(data)
    (OUT / f"structure_{name}.txt").write_text("\n".join(lines), encoding="utf-8")
    return lines


def main():
    build = get_build_id()
    print("buildId:", build)

    # ---- 1. Does ?page=2 differ from page 1? ----
    p1, s1 = fetch_json(build, f"{SERIES_SLUG}.json")
    p2, s2 = fetch_json(build, f"{SERIES_SLUG}.json?page=2")
    print(f"\nSeries JSON page1: {s1}, page2: {s2}")
    if not p1 or not p2:
        return
    d1 = p1["pageProps"]["data"]["pageData"]
    d2 = p2["pageProps"]["data"]["pageData"]
    slugs1 = [x["slug"] for x in d1["listData"]]
    slugs2 = [x["slug"] for x in d2["listData"]]
    print("total (site says):", d1.get("total"))
    print("page1 slugs:", slugs1[0], "...", slugs1[-1], f"({len(slugs1)})")
    print("page2 slugs:", slugs2[0], "...", slugs2[-1], f"({len(slugs2)})")
    print("page2 identical to page1 ->", slugs1 == slugs2)

    # ---- 2. Fetch every episode JSON by slug pattern ----
    total = int(d1.get("total") or len(slugs1))
    stem = re.sub(r"\d+$", "", slugs1[0])  # 'adhyatam-upanishad-'
    width = len(re.search(r"\d+$", slugs1[0]).group())  # 2
    print(f"\nChecking episodes 1..{total} by pattern '{stem}NN'")
    rows = []
    for n in range(1, total + 1):
        slug = f"{stem}{n:0{width}d}"
        data, status = fetch_json(build, f"{slug}.json?index={slug}")
        if n == 11 and data:
            for line in dump("episode_11", data)[:40]:
                print("   ", line)
        files = find_audio(data) if data else []
        size, code = (None, "-")
        if files:
            size, code = remote_size(BASE + files[0] if files[0].startswith("/") else files[0])
        rows.append((slug, status, files[0] if files else None, size, code))

    print(f"\n{'slug':32} {'json':8} {'bytes':>12}  file")
    for slug, status, f, size, code in rows:
        print(f"{slug:32} {status:8} {str(size):>12}  {f}")

    # ---- 3. Series index structure ----
    for name, path in [
        ("hindi_home", "audio-hindi-home.json?index=audio-hindi-home"),
        ("series_home_hindi", "audio-series-home-hindi.json?index=audio-series-home-hindi"),
    ]:
        data, status = fetch_json(build, path)
        print(f"\n=== {name}: {status} ===")
        if data:
            lines = dump(name, data)
            for line in lines[:60]:
                print("  ", line)
            print(f"   ... full outline in probe_output/structure_{name}.txt ({len(lines)} lines)")


if __name__ == "__main__":
    main()
