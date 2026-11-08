#!/usr/bin/env python3
"""catalog.py - list every series (Hindi + English) on oshoworld.com. Downloads NO audio.

Safe to stop (Ctrl+C) and re-run: progress is saved, and network failures
are never stored as results.
"""
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

import requests

BASE = "https://oshoworld.com"
FALLBACK_BUILD = "oae6oV2EY3UaGMuWKOyIB"
OUT = Path("probe_output")
OUT.mkdir(exist_ok=True)
STATE_FILE = OUT / "catalog.json"
SITEMAP_FILE = OUT / "sitemap_urls.txt"
OLD_FILE = OUT / "series_catalog.json"  # written by probe6; reused if present

session = requests.Session()
session.headers.update(
    {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"}
)


class NetworkDown(Exception):
    pass


def request(url):
    """GET with patient retries. Returns a response or raises NetworkDown."""
    for wait in [5, 15, 30, 60, 120, None]:
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.RequestException(f"HTTP {r.status_code}")
            time.sleep(0.8)  # polite delay
            return r
        except requests.RequestException as e:
            if wait is None:
                raise NetworkDown(str(e)[:150])
            print(f"  network problem ({type(e).__name__}), retrying in {wait}s")
            time.sleep(wait)


def get_json(path):
    r = request(BASE + path)
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    try:
        return r.json(), "ok"
    except ValueError:
        return None, "not JSON"


def get_build_id():
    r = request(f"{BASE}/audio-hindi-home")
    m = re.search(r'"buildId"\s*:\s*"([^"]+)"', r.text)
    if r.status_code == 200 and m:
        return m.group(1)
    print("Could not read buildId; using the last known one.")
    return FALLBACK_BUILD


def load_sitemap_urls():
    if SITEMAP_FILE.exists():
        return SITEMAP_FILE.read_text(encoding="utf-8").split()
    r = request(f"{BASE}/sitemap.xml")
    root = ET.fromstring(r.content)
    urls = [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text]
    SITEMAP_FILE.write_text("\n".join(urls), encoding="utf-8")
    return urls


def episode_groups(urls):
    """Group slugs ending in a number by their name stem: adhyatam-upanishad-01 -> adhyatam-upanishad."""
    groups = defaultdict(list)
    for u in urls:
        p = urlparse(u).path.strip("/")
        m = re.match(r"^([^/]+)-(\d{1,3})$", p)
        if m:
            groups[m.group(1)].append(p)
    return groups


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    state = {"series": {}, "stems_done": {}, "orphans": []}
    if OLD_FILE.exists():
        old = json.loads(OLD_FILE.read_text(encoding="utf-8"))
        for slug, v in old.items():
            if v.get("id"):
                state["series"][v["id"]] = {
                    "slug": slug, "title": v.get("title"), "language": v.get("language"),
                }
    return state


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def resolve(build, slug):
    """Series info for an episode page or a series page. None = not audio. 'NO_SERIES' = episode without series."""
    d, _ = get_json(f"/_next/data/{build}/{slug}.json?index={slug}")
    if not d:
        return None
    try:
        data = d["pageProps"]["data"]
        ptype = data["pageType"]["pageType"][0]
        if ptype == "audio-detail":
            a = data["pageData"]["audioData"]
            if not a.get("series_id"):
                return "NO_SERIES"
            return {"id": a["series_id"], "slug": a.get("series_slug"),
                    "title": a.get("series_name"), "language": a.get("language")}
        if ptype == "audio-item-list":
            c = data["pageData"]["categoryData"]
            return {"id": c["_id"], "slug": c["slug"],
                    "title": c.get("title"), "language": c.get("language")}
    except (KeyError, TypeError, IndexError):
        pass
    return None


def discover(state, build, groups):
    todo = [s for s in sorted(groups) if s not in state["stems_done"]]
    print(f"Phase 1: {len(todo)} name groups to check (of {len(groups)}), ~{len(todo) * 1.2 / 60:.0f} min")
    for i, stem in enumerate(todo, 1):
        rep = sorted(groups[stem])[0]
        res = resolve(build, rep)
        if res == "NO_SERIES":
            state["orphans"].append(rep)
            state["stems_done"][stem] = None
        elif res:
            state["series"].setdefault(
                res["id"], {k: res[k] for k in ("slug", "title", "language")}
            )
            state["stems_done"][stem] = res["id"]
        else:
            state["stems_done"][stem] = None
        if i % 25 == 0:
            save_state(state)
            print(f"  {i}/{len(todo)}  series so far: {len(state['series'])}")


def count_episodes(state):
    series = state["series"]
    todo = [sid for sid, s in series.items() if "count" not in s]
    print(f"Phase 2: counting episodes for {len(todo)} series, ~{len(todo) * 1.0 / 60:.0f} min")
    for i, sid in enumerate(todo, 1):
        s = series[sid]
        d, st = get_json(f"/api/server/audio/get-all-audios-list/{sid}")
        if isinstance(d, list):
            idx = [x.get("index") for x in d if isinstance(x.get("index"), int)]
            s["count"] = len(d)
            s["episodes"] = [x.get("slug") for x in d]
            s["no_file"] = [x.get("slug") for x in d if not x.get("file")]
            s["gaps"] = sorted(set(range(min(idx), max(idx) + 1)) - set(idx)) if idx else []
            s["dups"] = sorted({n for n in idx if idx.count(n) > 1})
            s.pop("count_error", None)
        else:
            s["count_error"] = st
        if i % 25 == 0:
            save_state(state)
            print(f"  {i}/{len(todo)}")


def show(label, items, n=10):
    print(f"  {label}: {len(items)}" + (f"  e.g. {items[:n]}" if items else ""))


def summary(state, groups):
    series = state["series"]
    lang = defaultdict(lambda: [0, 0])
    for s in series.values():
        entry = lang[s.get("language") or "?"]
        entry[0] += 1
        entry[1] += s.get("count", 0)
    print("\n=== SUMMARY ===")
    for name, (n, e) in sorted(lang.items()):
        print(f"  {name:10} series={n:4}  episodes={e}")
    print("  site claims: Hindi 160 series / ~3148 discourses; English 175 series")
    print("--- problems ---")
    show("series not yet counted", [s["slug"] for s in series.values() if "count" not in s])
    show("series where the list call failed", [s["slug"] for s in series.values() if s.get("count_error")])
    show("series with episodes lacking a file path", [s["slug"] for s in series.values() if s.get("no_file")])
    show("series with index gaps", [f"{s['slug']}:{s['gaps']}" for s in series.values() if s.get("gaps")])
    show("series with duplicate indexes", [s["slug"] for s in series.values() if s.get("dups")])
    show("episodes with no series id", state["orphans"])
    if groups:
        all_ep = {e for s in series.values() for e in s.get("episodes", [])}
        series_slugs = {s["slug"] for s in series.values()}
        stems = [st for st, sid in state["stems_done"].items() if sid]
        unclaimed = sorted({x for st in stems for x in groups.get(st, [])
                            if x not in all_ep and x not in series_slugs})
        show("sitemap episodes not in any series list", unclaimed)
        (OUT / "unclaimed_slugs.txt").write_text("\n".join(unclaimed), encoding="utf-8")


def main():
    state = load_state()
    groups = {}
    try:
        build = get_build_id()
        groups = episode_groups(load_sitemap_urls())
        discover(state, build, groups)
        count_episodes(state)
        print("\nAll phases finished.")
    except NetworkDown as e:
        print(f"\nNetwork problem, stopped safely ({e}). Fix the connection and re-run.")
    except KeyboardInterrupt:
        print("\nStopped by you. Progress saved.")
    finally:
        save_state(state)
    summary(state, groups)


if __name__ == "__main__":
    main()
