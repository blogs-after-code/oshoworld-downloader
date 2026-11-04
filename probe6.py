#!/usr/bin/env python3
"""Probe 6: build the series catalog from sitemap.xml. Downloads NO audio."""
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import requests

BASE = "https://oshoworld.com"
FALLBACK_BUILD = "oae6oV2EY3UaGMuWKOyIB"
OUT = Path("probe_output")
OUT.mkdir(exist_ok=True)
CACHE = OUT / "series_catalog_cache.json"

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


def sitemap_urls(url, depth=0):
    """Return all <loc> URLs; follows sitemap index files."""
    r = get(url)
    if r is None or r.status_code != 200:
        print(f"  sitemap fetch failed: {url}")
        return []
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError as e:
        print(f"  sitemap parse failed: {url} ({e})")
        return []
    locs = [el.text.strip() for el in root.iter() if el.tag.endswith("loc") and el.text]
    if root.tag.endswith("sitemapindex") and depth < 2:
        urls = []
        for child in locs:
            print("  child sitemap:", child)
            urls.extend(sitemap_urls(child, depth + 1))
        return urls
    return locs


def check_slug(build, slug):
    """Ask the site what this page is. Returns a small info dict."""
    r = get(f"{BASE}/_next/data/{build}/{slug}.json")
    if r is None:
        return {"status": "no response"}
    if r.status_code != 200:
        return {"status": f"HTTP {r.status_code}"}
    try:
        d = r.json()["pageProps"]["data"]
        ptype = d["pageType"]["pageType"][0]
    except (ValueError, KeyError, TypeError, IndexError):
        return {"status": "unexpected shape"}
    info = {"status": "ok", "pageType": ptype}
    if ptype == "audio-item-list":
        try:
            pd = d["pageData"]
            cat = pd["categoryData"]
            info.update(
                id=cat.get("_id"),
                title=cat.get("title"),
                language=cat.get("language"),
                total=pd.get("total"),
            )
        except (KeyError, TypeError):
            info["status"] = "series shape unexpected"
    return info


def main():
    build = get_build_id()
    print("buildId:", build)

    urls = sitemap_urls(f"{BASE}/sitemap.xml")
    print(f"\nURLs in sitemap: {len(urls)}")
    (OUT / "sitemap_urls.txt").write_text("\n".join(urls), encoding="utf-8")

    slugs = []
    for u in urls:
        p = urlparse(u).path.strip("/")
        if p and "/" not in p:
            slugs.append(p)
    slugs = list(dict.fromkeys(slugs))  # unique, keep order
    cands = [s for s in slugs if re.search(r"-\d+-\d+$", s)]
    cand_set = set(cands)
    print(f"single-segment slugs: {len(slugs)}")
    print(f"series-like slugs (end in -N-M): {len(cands)}")
    print("sample series-like:", cands[:6])
    print("sample others     :", [s for s in slugs if s not in cand_set][:6])

    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    todo = [s for s in cands if s not in cache]
    print(f"\nVerifying {len(todo)} slugs (~{len(todo) * 1.2 / 60:.0f} min). "
          "Ctrl+C is safe; re-running resumes where it stopped.")
    try:
        for i, slug in enumerate(todo, 1):
            cache[slug] = check_slug(build, slug)
            if i % 25 == 0:
                CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  {i}/{len(todo)}")
    except KeyboardInterrupt:
        print("\nInterrupted; saving progress.")
    finally:
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")

    series = {s: v for s, v in cache.items() if v.get("pageType") == "audio-item-list"}
    others = Counter(v.get("pageType") or v.get("status") for s, v in cache.items() if s not in series)
    by_lang = Counter(v.get("language") for v in series.values())
    eps_by_lang = Counter()
    for v in series.values():
        eps_by_lang[v.get("language")] += int(v.get("total") or 0)

    print("\n=== RESULT ===")
    print("series found, by language:", dict(by_lang))
    print("episodes (sum of series totals), by language:", dict(eps_by_lang))
    print("site claims: Hindi 160 series / ~3148 discourses; English 175 series")
    print("series-like slugs that were NOT series:", dict(others))
    (OUT / "series_catalog.json").write_text(
        json.dumps(series, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print("Saved probe_output/series_catalog.json")


if __name__ == "__main__":
    main()
