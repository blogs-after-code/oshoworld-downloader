#!/usr/bin/env python3
"""Probe 3: crawl whole series via episode JSON. Downloads NO audio."""
import json
import re
import time
from collections import deque
from pathlib import Path

import requests

BASE = "https://oshoworld.com"
FALLBACK_BUILD = "oae6oV2EY3UaGMuWKOyIB"
INDEX_SLUG = "audio-series-home-hindi"
TEST_SERIES = "adhyatam-upanishad-by-osho-1-17"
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
            time.sleep(1.0)  # polite delay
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
    r = get(f"{BASE}/_next/data/{build}/{path}")
    if r is None:
        return None, "no response"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    try:
        return r.json(), "ok"
    except ValueError:
        return None, "not JSON"


def crawl_series(build, series_slug):
    """Walk a series using the site's own episode links. Returns (expected, episodes, notes)."""
    notes = []
    data, status = fetch_json(build, f"{series_slug}.json")
    if not data:
        return 0, {}, [f"series JSON failed: {status}"]
    try:
        pd = data["pageProps"]["data"]["pageData"]
        expected = int(pd.get("total") or 0)
        queue = deque(x["slug"] for x in pd["listData"])
    except (KeyError, TypeError) as e:
        return 0, {}, [f"unexpected series JSON shape: {e!r}"]

    seen, episodes = set(), {}
    while queue:
        slug = queue.popleft()
        if slug in seen:
            continue
        seen.add(slug)
        ep, status = fetch_json(build, f"{slug}.json?index={slug}")
        if not ep:
            notes.append(f"episode JSON failed: {slug} ({status})")
            continue
        try:
            pdata = ep["pageProps"]["data"]["pageData"]
            a = pdata.get("audioData") or {}
        except (KeyError, TypeError):
            notes.append(f"unexpected episode JSON shape: {slug}")
            continue
        if a.get("series_slug") != series_slug:
            notes.append(f"skipped (other series): {slug} -> {a.get('series_slug')}")
            continue
        episodes[slug] = {
            "title": a.get("title"),
            "audio_index": a.get("audio_index"),
            "duration": a.get("duration"),
            "file": a.get("audioFile"),
        }
        for x in pdata.get("upNextAudioData") or []:
            if x.get("slug") and x["slug"] not in seen:
                queue.append(x["slug"])
        if len(episodes) % 10 == 0:
            print(f"    ...{len(episodes)} episodes so far")
    return expected, episodes, notes


def check_series(expected, episodes, notes):
    problems = list(notes)
    if expected and len(episodes) != expected:
        problems.append(f"count mismatch: site says {expected}, crawl found {len(episodes)}")
    idx = [e["audio_index"] for e in episodes.values() if isinstance(e["audio_index"], int)]
    if idx:
        gaps = sorted(set(range(min(idx), max(idx) + 1)) - set(idx))
        dups = sorted({i for i in idx if idx.count(i) > 1})
        if gaps:
            problems.append(f"gaps in audio_index: {gaps}")
        if dups:
            problems.append(f"duplicate audio_index: {dups}")
        print(f"    audio_index range: {min(idx)}..{max(idx)}")
    for slug, e in episodes.items():
        if not e["file"]:
            problems.append(f"no audio file in JSON: {slug}")
    return problems


def main():
    build = get_build_id()
    print("buildId:", build)

    # ---- 1. Series index: does any page=2 form return different series? ----
    base_path = f"{INDEX_SLUG}.json?index={INDEX_SLUG}"
    idx1, status = fetch_json(build, base_path)
    if not idx1:
        print("Series index failed:", status)
        return
    pd = idx1["pageProps"]["data"]["pageData"]
    items = pd["items"]
    print(f"\nSeries index page 1: {len(items)} items, total={pd['total'][0]['total']}")
    slugs1 = [x["slug"] for x in items]
    for label, path in [
        ("?page=2", f"{INDEX_SLUG}.json?page=2"),
        ("?index=..&page=2", f"{base_path}&page=2"),
    ]:
        d, st = fetch_json(build, path)
        if d:
            s2 = [x["slug"] for x in d["pageProps"]["data"]["pageData"].get("items", [])]
            print(f"  {label:18} -> {st}, {len(s2)} items, differs from page 1: {s2 != slugs1}")
        else:
            print(f"  {label:18} -> {st}")

    # ---- 2. Pick test series: the known one, smallest, largest on page 1 ----
    by_count = sorted(items, key=lambda x: x.get("count") or 0)
    picks = [TEST_SERIES]
    for x in (by_count[0], by_count[-1]):
        if x["slug"] not in picks:
            picks.append(x["slug"])
    titles = {x["slug"]: x for x in items}

    results = {}
    for slug in picks:
        info = titles.get(slug, {})
        print(f"\n=== Crawling: {slug} (index says count={info.get('count')}) ===")
        expected, episodes, notes = crawl_series(build, slug)
        problems = check_series(expected, episodes, notes)
        print(f"  expected={expected} found={len(episodes)}")
        print("  problems:", problems if problems else "none")
        results[slug] = {"expected": expected, "found": len(episodes), "problems": problems}

    (OUT / "probe3_result.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\nSaved probe_output/probe3_result.json")


if __name__ == "__main__":
    main()
