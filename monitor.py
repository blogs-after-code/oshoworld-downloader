#!/usr/bin/env python3
"""monitor.py - live progress and ETA for osho_dl.py.

Read-only: it only reads probe_output/catalog.json and <dest>/manifest.json.
Run it from ~/osho_dl in a second terminal. Quit with Ctrl+C (the download is not affected).
"""
import argparse
import json
import shutil
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

CATALOG = Path("probe_output/catalog.json")
WINDOW = 900        # seconds of history used to smooth the speed
STALL_AFTER = 300   # seconds without a new file before showing a warning


def human_time(sec):
    sec = int(sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    return f"{m}m {s}s"


def read_manifest(path):
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("files", {})
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser(description="Live ETA for osho_dl.py")
    ap.add_argument("--dest", required=True, help="same destination folder you gave osho_dl.py")
    ap.add_argument("--lang", choices=["hindi", "english", "both"], default="both")
    ap.add_argument("--interval", type=int, default=20, help="seconds between refreshes")
    args = ap.parse_args()

    if not CATALOG.exists():
        raise SystemExit("probe_output/catalog.json not found. Run this from ~/osho_dl.")
    langs = ["hindi", "english"] if args.lang == "both" else [args.lang]
    catalog = json.loads(CATALOG.read_text(encoding="utf-8")).get("series", {})
    total = sum(s.get("count") or 0 for s in catalog.values() if s.get("language") in langs)
    prefixes = tuple(l.capitalize() + "/" for l in langs)
    dest = Path(args.dest).expanduser()
    manifest = dest / "manifest.json"
    scope = " + ".join(l.capitalize() for l in langs)

    samples = deque()
    last_change = time.time()
    last_done = None
    try:
        while True:
            now = time.time()
            files = read_manifest(manifest)
            lines = [f"OSHO download monitor   (updated {datetime.now():%H:%M:%S}, "
                     f"every {args.interval}s, Ctrl+C to quit)", "",
                     f"Scope        : {scope}"]
            if files is None:
                lines.append("Waiting for manifest.json ... has osho_dl.py started yet?")
            else:
                mine = {k: v for k, v in files.items() if k.startswith(prefixes)}
                done, nbytes = len(mine), sum(mine.values())
                if last_done is None or done != last_done:
                    last_done, last_change = done, now
                samples.append((now, done, nbytes))
                while len(samples) > 2 and now - samples[0][0] > WINDOW:
                    samples.popleft()
                t0, d0, b0 = samples[0]
                span = now - t0
                per_s = (done - d0) / span if span >= 1 else 0
                mb_s = (nbytes - b0) / span / 1e6 if span >= 1 else 0
                remaining = max(total - done, 0)
                pct = 100 * done / total if total else 0
                avg_mb = nbytes / done / 1e6 if done else 0

                lines.append(f"Episodes     : {done} of about {total}  ({pct:.1f}%)")
                lines.append(f"Downloaded   : {nbytes / 1e9:.1f} GB so far"
                             + (f" (avg {avg_mb:.1f} MB per episode, est. total ~{total * avg_mb / 1e3:.0f} GB)"
                                if done else ""))
                lines.append(f"Speed        : {mb_s:.1f} MB/s, {per_s * 60:.1f} episodes/min "
                             f"(averaged over up to {WINDOW // 60} min)")
                if remaining == 0:
                    lines.append("Time left    : nothing left. Check anomalies.md for the final report.")
                elif per_s > 0:
                    eta = remaining / per_s
                    finish = datetime.now() + timedelta(seconds=eta)
                    lines.append(f"Time left    : {human_time(eta)}   (finish around {finish:%a %d %b, %H:%M})")
                else:
                    lines.append("Time left    : calculating ... (needs a few finished episodes)")
                if now - last_change > STALL_AFTER and remaining:
                    lines.append(f"WARNING      : no new episode for {human_time(now - last_change)}. "
                                 "Slow network, a very large file, or osho_dl.py has stopped.")
                try:
                    lines.append(f"Disk free    : {shutil.disk_usage(dest).free / 1e9:.0f} GB")
                except OSError:
                    lines.append("Disk free    : unknown (is the drive still mounted?)")
            print("\033[H\033[J" + "\n".join(lines), flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nMonitor stopped. The download is not affected.")


if __name__ == "__main__":
    main()
