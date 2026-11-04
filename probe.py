#!/usr/bin/env python3
"""Probe oshoworld.com structure. Downloads NO audio, only inspects pages."""
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://oshoworld.com"
DEFAULT_SERIES = f"{BASE}/adhyatam-upanishad-by-osho-1-17"
OUT = Path("probe_output")
OUT.mkdir(exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"
}
# Matches audio file URLs (absolute or relative) inside HTML/JS
MEDIA_RE = re.compile(
    r"[^\s\"'<>()\\]+\.(?:mp3|m4a|wav|ogg|aac)(?:\?[^\s\"'<>()\\]*)?", re.I
)

session = requests.Session()
session.headers.update(HEADERS)


def get(url, **kwargs):
    """GET with 3 retries and a polite delay. Returns response or None."""
    for attempt in range(1, 4):
        try:
            r = session.get(url, timeout=30, **kwargs)
            time.sleep(1.5)  # be polite to the server
            return r
        except requests.RequestException as e:
            print(f"  [retry {attempt}/3] {url} -> {e}")
            time.sleep(3)
    return None


def is_internal(url):
    return urlparse(url).netloc.replace("www.", "") == "oshoworld.com"


def episode_links(soup, stem, series_url):
    """Links on a series page that look like episode pages (slug contains the series stem)."""
    found = {}
    for a in soup.find_all("a", href=True):
        url = urljoin(BASE, a["href"]).split("#")[0]
        if not is_internal(url):
            continue
        if stem in urlparse(url).path and url.split("?")[0] != series_url.split("?")[0]:
            found.setdefault(url, a.get_text(" ", strip=True))
    return found


def main():
    series_url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SERIES
    slug = urlparse(series_url).path.strip("/")
    stem = slug.split("-by-osho")[0]
    print(f"Series URL : {series_url}\nSlug stem  : {stem}\n")

    # ---- 1. Walk the pages of the series ----
    all_eps = {}
    for page in range(1, 51):
        url = series_url if page == 1 else f"{series_url}?page={page}"
        r = get(url)
        if r is None or r.status_code != 200:
            print(f"Page {page}: status {getattr(r, 'status_code', 'no response')} -> stop")
            break
        (OUT / f"series_page_{page}.html").write_text(r.text, encoding="utf-8")
        soup = BeautifulSoup(r.text, "html.parser")
        eps = episode_links(soup, stem, series_url)
        new = {u: t for u, t in eps.items() if u not in all_eps}
        print(f"Page {page}: {len(eps)} episode-like links, {len(new)} new")
        if page == 1:
            # Save every internal link so we can see the real pattern if the filter missed
            with open(OUT / "page1_all_links.txt", "w", encoding="utf-8") as f:
                for a in soup.find_all("a", href=True):
                    f.write(f"{a.get_text(' ', strip=True)[:60]!r}\t{urljoin(BASE, a['href'])}\n")
        if not new:
            break
        all_eps.update(new)

    print(f"\nTotal episodes found: {len(all_eps)}")
    for i, (u, t) in enumerate(all_eps.items(), 1):
        print(f"  {i:>2}. {t[:50]!r:55} {u}")

    if not all_eps:
        print("\nNo episode links matched. Check probe_output/page1_all_links.txt")
        return

    # ---- 2. Inspect the first episode page for media ----
    ep_url = next(iter(all_eps))
    print(f"\nInspecting episode page: {ep_url}")
    r = get(ep_url)
    if r is None or r.status_code != 200:
        print("Could not load episode page.")
        return
    (OUT / "episode_1.html").write_text(r.text, encoding="utf-8")
    soup = BeautifulSoup(r.text, "html.parser")
    print("Title:", soup.title.get_text(strip=True) if soup.title else None)

    candidates = []
    for tag in soup.find_all(["audio", "source"]):
        if tag.get("src"):
            candidates.append(("<audio/source src>", tag["src"]))
    for a in soup.find_all("a", href=True):
        if "download" in a.get_text(" ", strip=True).lower() or a.has_attr("download"):
            candidates.append(("Download link", a["href"]))
    text = r.text.replace("\\/", "/")  # unescape JSON-style slashes
    for m in MEDIA_RE.findall(text):
        candidates.append(("regex in page", m))

    seen, media = set(), []
    for how, link in candidates:
        full = urljoin(ep_url, link)
        if full not in seen:
            seen.add(full)
            media.append((how, full))

    print(f"\nMedia candidates found: {len(media)}")
    for how, link in media:
        print(f"  [{how}] {link}")

    # ---- 3. Test the first audio-looking candidate WITHOUT downloading it ----
    audio = [m for m in media if MEDIA_RE.search(m[1])]
    test = audio[0][1] if audio else (media[0][1] if media else None)
    if test:
        print(f"\nTesting (first byte only): {test}")
        rr = get(test, headers={"Range": "bytes=0-0", "Referer": ep_url}, stream=True)
        if rr is not None:
            print("  status        :", rr.status_code)
            print("  content-type  :", rr.headers.get("Content-Type"))
            print("  content-range :", rr.headers.get("Content-Range"))
            print("  content-length:", rr.headers.get("Content-Length"))
            rr.close()
    else:
        print("\nNo media URL in the static HTML. It is probably loaded by JavaScript.")


if __name__ == "__main__":
    main()
