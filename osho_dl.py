#!/usr/bin/env python3
"""osho_dl.py - download OSHO discourses from oshoworld.com into <dest>/<Language>/<Series>/.

Needs probe_output/catalog.json (made by catalog.py), so run it from ~/osho_dl.
Never deletes your files. Stop with Ctrl+C any time; run the same command to resume.
Writes <dest>/anomalies.md (overall report), <dest>/manifest.json (remembers verified files),
and a STATUS.md inside every series folder.
"""
import argparse
import json
import os
import re
import shutil
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

import requests

BASE = "https://oshoworld.com"
CATALOG = Path("probe_output/catalog.json")
UNCLAIMED = Path("probe_output/unclaimed_slugs.txt")
SITE_CLAIMS = {"hindi": "160 series / about 3148 discourses", "english": "175 series"}
LANG_ORDER = {"hindi": 0, "english": 1}
STATUS_NAME = "STATUS.md"
OK_PREFIXES = ("already have it", "downloaded")
MIN_AUDIO_BYTES = 200_000
DISK_MARGIN = 500 * 1024 * 1024
MAX_ATTEMPTS = 5
CHUNK = 1024 * 1024
STREAK_LIMIT = 5

CATS = {
    "missing": "Missing: download failed after retries",
    "incomplete": "Incomplete, wrong size, or could not be verified",
    "corrupt": "Corrupt or suspect audio",
    "extra": "Extra files and folders (not expected from the site list)",
    "series": "Series list problems (site data)",
}

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Accept-Encoding": "identity",
})


class NetworkDown(Exception):
    pass


class DiskFull(Exception):
    pass


# ---------- small helpers ----------

def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def clean(text, max_bytes=120):
    """Make text safe for Linux/NTFS/exFAT file names."""
    text = (text or "").replace("\xa0", " ")
    text = re.sub(r'[\x00-\x1f<>:"/\\|?*]', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    while len(text.encode("utf-8")) > max_bytes:
        text = text[:-1]
    return text.strip(" .") or "untitled"


def episode_filename(idx, file_path, pos):
    raw = unquote(file_path.split("?")[0].rsplit("/", 1)[-1]) or "audio.mp3"
    stem, ext = os.path.splitext(raw)
    ext = re.sub(r"[^A-Za-z0-9.]", "", ext)[:8] or ".mp3"
    prefix = f"{idx:03d}" if isinstance(idx, int) else f"x{pos:03d}"
    return f"{prefix} - {clean(stem, 140)}{ext}"


def build_url(file_path):
    if file_path.startswith("http"):
        return file_path
    return BASE + "/" + quote(file_path.lstrip("/"), safe="/%")


def audio_problem(path):
    """None = looks fine. ('bad', msg) = clearly not audio. ('odd', msg) = unusual but plausible."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(4)
    if size < MIN_AUDIO_BYTES:
        return "bad", f"only {size} bytes"
    if head[:1] in (b"<", b"{"):
        return "bad", "looks like a web page or JSON, not audio"
    if head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return None
    return "odd", f"unrecognised start bytes {head!r}"


def quarantine(src, final):
    """Rename src to '<final>.bad' (never overwrites, never deletes)."""
    target = final.with_name(final.name + ".bad")
    n = 2
    while target.exists():
        target = final.with_name(f"{final.name}.bad{n}")
        n += 1
    src.replace(target)
    return target


class Ctx:
    def __init__(self, dest):
        self.dest = dest
        self.state_path = dest / "manifest.json"
        saved = load_json(self.state_path, {})
        self.files = saved.get("files", {})
        self.odd = saved.get("odd", {})
        self.stats = defaultdict(int)
        self.anoms = {k: [] for k in CATS}
        self.streak = 0
        self.series_done = 0

    def flag(self, cat, text):
        self.anoms[cat].append(text)

    def ok(self):
        self.streak = 0

    def fail(self):
        self.streak += 1
        if self.streak >= STREAK_LIMIT:
            raise NetworkDown(f"{STREAK_LIMIT} requests in a row failed. Check your internet "
                              "connection or VPN, then run the same command to resume")

    def save(self):
        save_json(self.state_path, {"files": self.files, "odd": self.odd})


def accept(ctx, rel, size, problem):
    ctx.files[rel] = size
    if problem:  # only 'odd' reaches here
        ctx.odd[rel] = problem[1]
        ctx.flag("corrupt", f"{rel}: {problem[1]} (size matches the site; file kept, play it to check)")
    else:
        ctx.odd.pop(rel, None)


# ---------- network ----------

def api_list(sid):
    last = "unknown error"
    for wait in (5, 15, 30, None):
        try:
            r = session.get(f"{BASE}/api/server/audio/get-all-audios-list/{sid}", timeout=30)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    time.sleep(0.8)
                    return data, None
                last = "unexpected response shape"
            else:
                last = f"HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as e:
            last = type(e).__name__
        if wait is None:
            break
        time.sleep(wait)
    return None, last


def remote_size(url):
    r = session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=30)
    try:
        if r.status_code == 206:
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
            return int(m.group(1)) if m else None
        if r.status_code == 200 and r.headers.get("Content-Length"):
            return int(r.headers["Content-Length"])
        return None
    finally:
        r.close()


def fetch_to_part(url, part):
    """One attempt: append to <part>, resuming if it already exists. Returns server's total size or None."""
    existing = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={existing}-"} if existing else {}
    with session.get(url, headers=headers, stream=True, timeout=(15, 60)) as r:
        total = None
        if r.status_code == 416:  # our partial file is not usable as a resume point
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
            total = int(m.group(1)) if m else None
            if total is not None and existing == total:
                return total
            part.unlink(missing_ok=True)  # our own temp file; start again
            raise IOError("resume rejected, starting over")
        if r.status_code == 206:
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
            total = int(m.group(1)) if m else None
            mode = "ab"
        elif r.status_code == 200:
            total = int(r.headers["Content-Length"]) if r.headers.get("Content-Length") else None
            mode, existing = "wb", 0
        else:
            raise IOError(f"HTTP {r.status_code}")
        if total is not None and shutil.disk_usage(part.parent).free < (total - existing) + DISK_MARGIN:
            raise DiskFull("stopped: the disk is almost full. Free some space, then run the same command to resume")
        with open(part, mode) as f:
            for chunk in r.iter_content(CHUNK):
                f.write(chunk)
    return total


def download_file(url, part):
    """Up to MAX_ATTEMPTS tries. Returns ('ok', size, None) or ('failed', None, reason)."""
    last = "unknown error"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            total = fetch_to_part(url, part)
            size = part.stat().st_size
            if size == 0:
                raise IOError("empty response")
            if total is not None and size != total:
                raise IOError(f"incomplete ({size} of {total} bytes)")
            return "ok", size, None
        except DiskFull:
            raise
        except (requests.RequestException, OSError) as e:
            last = f"{type(e).__name__}: {str(e)[:100]}"
            if attempt < MAX_ATTEMPTS:
                time.sleep(min(5 * attempt * attempt, 60))
    return "failed", None, last


# ---------- per-episode / per-series logic ----------

def handle_episode(ctx, url, final, rel):
    """Make sure `final` exists and is verified. Returns a short status string."""
    part = final.with_name(final.name + ".part")
    if final.exists():
        size = final.stat().st_size
        if ctx.files.get(rel) == size:
            if rel in ctx.odd:
                ctx.flag("corrupt", f"{rel}: {ctx.odd[rel]} (file kept, play it to check)")
            ctx.stats["already_ok"] += 1
            return "already have it"
        try:
            remote = remote_size(url)
        except requests.RequestException:
            remote = None
        if remote is None:
            ctx.stats["unverified"] += 1
            ctx.flag("incomplete", f"{rel}: file exists but its size could not be checked; left untouched")
            return "could not verify, left untouched"
        if remote == size:
            problem = audio_problem(final)
            if problem is None or problem[0] == "odd":
                accept(ctx, rel, size, problem)
                ctx.stats["already_ok"] += 1
                return "already have it (verified)"
            moved = quarantine(final, final)
            ctx.stats["corrupt"] += 1
            ctx.flag("corrupt", f"{rel}: existing file is {problem[1]}; moved to '{moved.name}', downloading again")
        elif size < remote and not part.exists():
            final.replace(part)
            ctx.flag("incomplete", f"{rel}: existing file had {size} of {remote} bytes; resuming it")
        else:
            moved = quarantine(final, final)
            ctx.flag("incomplete", f"{rel}: existing file has {size} bytes but the site says {remote}; "
                                   f"moved to '{moved.name}', downloading again")

    result, size, err = download_file(url, part)
    if result != "ok":
        ctx.stats["failed"] += 1
        ctx.flag("missing", f"{rel}: {err}")
        ctx.fail()
        return f"FAILED ({err})"
    ctx.ok()
    problem = audio_problem(part)
    if problem and problem[0] == "bad":
        moved = quarantine(part, final)
        ctx.stats["corrupt"] += 1
        ctx.flag("corrupt", f"{rel}: downloaded {size} bytes but {problem[1]}; kept as '{moved.name}'")
        return f"SUSPECT ({problem[1]})"
    part.replace(final)
    accept(ctx, rel, size, problem)
    ctx.stats["downloaded"] += 1
    ctx.stats["bytes"] += size
    ctx.save()
    time.sleep(1)
    return f"downloaded {size / 1048576:.1f} MB" + (" (odd header, flagged)" if problem else "")


def scan_extras(folder, expected_names):
    extras = []
    if folder.exists():
        for p in sorted(folder.iterdir()):
            if p.name in expected_names or p.name == STATUS_NAME:
                continue
            if p.name.endswith(".part") and p.name[:-5] in expected_names:
                continue  # unfinished download of an expected file; resumes next run
            extras.append(p.name)
    return extras


def write_status(folder, where, meta, site_count, expected_names, results, new, stopped, list_error):
    """Write STATUS.md into the series folder. Returns the overall label (also printed by the caller)."""
    problems = [t for cat in CATS for t in new[cat]]
    bad_eps = [n for n, st in results.items() if not st.startswith(OK_PREFIXES)]
    ok_count = sum(1 for st in results.values() if st.startswith(OK_PREFIXES))

    if list_error:
        label = "COULD NOT CHECK"
        summary = f"The episode list for this series could not be fetched ({list_error}). Nothing was downloaded."
    elif stopped:
        label = "INCOMPLETE"
        summary = f"The run was stopped before this series finished ({stopped}). Run the same command again to continue."
    elif problems or bad_eps:
        label = "ATTENTION NEEDED"
        summary = "Something is not right. See the problem list below."
    else:
        label = "ALL OK"
        summary = "Every expected episode is on disk and passed the checks. No problems found."

    lines = [f"# {where}", "", f"**Overall: {label}**", "", summary, "",
             f"- Last checked: {datetime.now():%Y-%m-%d %H:%M}",
             f"- Episodes the site lists: {site_count if site_count is not None else 'unknown'}"
             + (f" (earlier catalog said {meta['count']})" if meta.get("count") not in (None, site_count) else ""),
             f"- Episodes expected here: {len(expected_names)}",
             f"- Episodes OK on disk: {ok_count} of {len(expected_names)}", "",
             "## Problems", ""]
    lines += [f"- {t}" for t in problems] if problems else ["None found."]
    lines += ["", "## Episodes", "", "| File | Status |", "|---|---|"]
    for name in expected_names:
        lines.append(f"| {name} | {results.get(name, 'not attempted (run stopped)')} |")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / STATUS_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as e:
        print(f"  (could not write {STATUS_NAME}: {e})")
    return label


def process_series(ctx, pos, total, label, folder_name, sid, meta):
    where = f"{label}/{folder_name}"
    folder = ctx.dest / label / folder_name
    start = {k: len(v) for k, v in ctx.anoms.items()}
    print(f"\n[{pos}/{total}] {where}", flush=True)
    data, err = api_list(sid)
    if data is None:
        ctx.flag("series", f"{where}: could not fetch the episode list ({err}); nothing downloaded for it")
        new = {k: ctx.anoms[k][start[k]:] for k in CATS}
        print(f"  -> {write_status(folder, where, meta, None, [], {}, new, None, err)}")
        ctx.fail()
        return
    ctx.ok()

    def idx_of(x):
        return x["index"] if isinstance(x.get("index"), int) else None

    rows = sorted((x for x in data if isinstance(x, dict)), key=lambda x: (idx_of(x) is None, idx_of(x) or 0))
    idxs = [idx_of(x) for x in rows if idx_of(x) is not None]
    if idxs:
        gaps = sorted(set(range(min(idxs), max(idxs) + 1)) - set(idxs))
        dups = sorted({n for n in idxs if idxs.count(n) > 1})
        if gaps:
            ctx.flag("series", f"{where}: site list has no episode number(s) {gaps}")
        if dups:
            ctx.flag("series", f"{where}: site list repeats episode number(s) {dups}")
    if meta.get("count") is not None and meta["count"] != len(rows):
        ctx.flag("series", f"{where}: catalog counted {meta['count']} episodes, site now lists {len(rows)}")

    expected = {}
    for n, x in enumerate(rows, 1):
        fp, title = x.get("file"), x.get("title")
        if not fp:
            ctx.flag("series", f"{where}: episode '{title}' (number {x.get('index')}) has no audio file on the site")
            continue
        name = episode_filename(idx_of(x), fp, n)
        if name in expected:
            ctx.flag("series", f"{where}: episode '{title}' (number {x.get('index')}) skipped, "
                               f"same file name as an earlier entry ({name})")
            continue
        expected[name] = build_url(fp)
    ctx.stats["expected"] += len(expected)

    folder.mkdir(parents=True, exist_ok=True)
    results = {}
    completed = False
    try:
        for i, (name, url) in enumerate(expected.items(), 1):
            print(f"  [{i:02d}/{len(expected)}] {name[:70]} ... ", end="", flush=True)
            results[name] = handle_episode(ctx, url, folder / name, f"{where}/{name}")
            print(results[name], flush=True)
        for extra in scan_extras(folder, set(expected)):
            hint = " (quarantined suspect file)" if ".bad" in extra else ""
            ctx.flag("extra", f"{where}/{extra}{hint}")
        completed = True
    finally:  # runs on success, Ctrl+C, network stop and disk-full alike
        new = {k: ctx.anoms[k][start[k]:] for k in CATS}
        stopped = None if completed else "interrupted or stopped by an error"
        print(f"  -> {STATUS_NAME}: {write_status(folder, where, meta, len(rows), list(expected), results, new, stopped, None)}")


# ---------- report ----------

def write_report(ctx, args, selected_n, started, stop, notes, unclaimed):
    s = ctx.stats
    out = ["# OSHO download report", ""]
    out.append(f"- Started: {started:%Y-%m-%d %H:%M} | Written: {datetime.now():%Y-%m-%d %H:%M}")
    out.append(f"- Scope: language = {args.lang}" + (f", filter = '{args.only}'" if args.only else ""))
    out.append(f"- Status: {stop or 'finished normally'}")
    out.append(f"- Series processed: {ctx.series_done} of {selected_n}")
    out += [
        f"- Episodes expected in processed series: {s['expected']}",
        f"- Already on disk and verified: {s['already_ok']}",
        f"- Downloaded this run: {s['downloaded']} ({s['bytes'] / 1e9:.2f} GB)",
        f"- Failed (missing): {s['failed']}",
        f"- Suspect files quarantined as .bad: {s['corrupt']}",
        f"- Could not be verified: {s['unverified']}",
        "", "## Anomalies", "",
    ]
    for key, title in CATS.items():
        items = ctx.anoms[key]
        out.append(f"### {title} ({len(items)})")
        out.append("")
        out += [f"- {t}" for t in items] if items else ["None found."]
        out.append("")
    if notes:
        out += ["## Notes", ""] + [f"- {n}" for n in notes]
    if unclaimed:
        out += ["", "Sitemap page names not in any series list:", "", "```"] + unclaimed + ["```"]
    (ctx.dest / "anomalies.md").write_text("\n".join(out) + "\n", encoding="utf-8")


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description="Download OSHO discourses, folder by series.")
    ap.add_argument("--dest", required=True, help="destination folder (its parent, e.g. the mounted drive, must exist)")
    ap.add_argument("--lang", choices=["hindi", "english", "both"], default="both")
    ap.add_argument("--only", help="only series whose name contains this text (use for a small test)")
    args = ap.parse_args()

    if not CATALOG.exists():
        raise SystemExit("probe_output/catalog.json not found. Run this from ~/osho_dl after catalog.py.")
    dest = Path(args.dest).expanduser()
    if not dest.parent.is_dir():
        raise SystemExit(f"{dest.parent} does not exist. Is the drive mounted? Nothing was created.")
    try:
        dest.mkdir(exist_ok=True)
    except OSError as e:
        raise SystemExit(f"Cannot create {dest}: {e}")

    catalog = load_json(CATALOG, {}).get("series", {})
    ordered = sorted(catalog.items(), key=lambda kv: (LANG_ORDER.get(kv[1].get("language"), 9),
                                                       (kv[1].get("title") or "").lower()))
    used = defaultdict(set)  # label -> lower-case folder names (decided over ALL series, so names stay stable)
    plan = []
    for sid, meta in ordered:
        lang = meta.get("language") or "unknown"
        label = lang.capitalize()
        name = clean(meta.get("title") or meta.get("slug") or sid, 100)
        if name.lower() in used[label]:
            name = f"{name} [{clean(meta.get('slug') or sid, 40)}]"
        used[label].add(name.lower())
        plan.append((sid, meta, lang, label, name))

    selected = [p for p in plan if args.lang in ("both", p[2])]
    if args.only:
        needle = args.only.lower()
        selected = [p for p in selected
                    if needle in (p[1].get("slug") or "").lower() or needle in (p[1].get("title") or "").lower()]
    if not selected:
        raise SystemExit("No series matched.")

    ctx = Ctx(dest)
    started = datetime.now()
    print(f"Destination : {dest}  ({shutil.disk_usage(dest).free / 1e9:.0f} GB free)")
    print(f"Series      : {len(selected)}")
    print("Stop with Ctrl+C any time; run the same command again to resume.")

    stop = None
    try:
        for pos, (sid, meta, lang, label, name) in enumerate(selected, 1):
            process_series(ctx, pos, len(selected), label, name, sid, meta)
            ctx.series_done += 1
    except KeyboardInterrupt:
        stop = "stopped by you (Ctrl+C); run the same command to resume"
    except (NetworkDown, DiskFull) as e:
        stop = f"stopped: {e}" if not str(e).startswith("stopped") else str(e)
    finally:
        ctx.save()
    print()

    if stop is None and not args.only:  # folders on disk that no series explains
        for label in sorted({p[3] for p in selected}):
            base = dest / label
            if base.is_dir():
                for sub in sorted(base.iterdir()):
                    if sub.is_dir() and sub.name.lower() not in used[label]:
                        ctx.flag("extra", f"{label}/{sub.name}: folder does not match any series on the site")
                    elif sub.is_file():
                        ctx.flag("extra", f"{label}/{sub.name}: loose file in the language folder")

    notes, unclaimed = [], []
    if not args.only:
        for lang in sorted({p[2] for p in selected}, key=lambda l: LANG_ORDER.get(l, 9)):
            metas = [p[1] for p in plan if p[2] == lang]
            eps = sum(m.get("count") or 0 for m in metas)
            notes.append(f"{lang.capitalize()}: site data lists {len(metas)} series and {eps} episodes; "
                         f"the site's own text claims {SITE_CLAIMS.get(lang, 'n/a')}.")
        if UNCLAIMED.exists():
            unclaimed = [l.strip() for l in UNCLAIMED.read_text(encoding="utf-8").splitlines() if l.strip()]
            if unclaimed:
                notes.append(f"{len(unclaimed)} sitemap page names look like episodes but belong to no series "
                             "list, so they were not downloaded (listed at the bottom).")

    write_report(ctx, args, len(selected), started, stop, notes, unclaimed)
    s = ctx.stats
    print(stop or "Finished.")
    print(f"Downloaded {s['downloaded']} files ({s['bytes'] / 1e9:.2f} GB), already had {s['already_ok']}, "
          f"failed {s['failed']}, suspect {s['corrupt']}.")
    print(f"Report: {dest / 'anomalies.md'}")


if __name__ == "__main__":
    main()
