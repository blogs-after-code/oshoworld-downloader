# oshoworld-downloader

A small personal-use Python tool that lists the audio discourse series published on oshoworld.com and downloads them into one folder per series, with resume support and a per-folder status report.

## Disclaimer

Please read this before using the tool.

- **Not affiliated.** This project is an independent hobby tool. It is not affiliated with, endorsed by, or connected to oshoworld.com or the Osho International Foundation.
- **No audio included.** This repository contains code only. It does not contain, host, or distribute any audio, text, or images from the website.
- **Copyright.** All discourses and related material belong to their respective copyright holders. Use the tool only for personal, non-commercial, educational listening. Do not redistribute what you download.
- **Follow the site's rules.** You are responsible for reading and following the website's Terms of Use and `robots.txt` at the time you run this tool. If the site disallows automated downloading, do not use it.
- **Be polite.** The scripts deliberately download one file at a time with short pauses. Please do not remove the delays or add parallel downloads.
- **No warranty.** The software is provided "as is". The website can change at any time and break the tool, and the authors accept no responsibility for how it is used.
- **Takedown.** If a rights holder asks for this repository to be changed or removed, the maintainer will comply.

## Requirements

- Linux (written and tested on Ubuntu 24.04)
- Python 3.10 or newer
- Free disk space: the full library is large (roughly 200 to 250 GB, an estimate), so use an external drive if needed
- Python packages: `requests`, `beautifulsoup4` (free, installed in the steps below)

## Which file does what

| File | What it does | When to run it | Example |
|---|---|---|---|
| `catalog.py` | Reads the site's sitemap and API, and builds a list of every Hindi and English series with its episode count. Saves it to `probe_output/catalog.json`. Downloads no audio. | Once at the start, and again later if you want to pick up new series. Takes about 20 to 30 minutes. Safe to stop and re-run. | `python catalog.py` |
| `osho_dl.py` | The downloader. Reads the catalog, downloads episodes into `<dest>/<Language>/<Series>/`, resumes interrupted files, checks each file, and writes reports. | After `catalog.py`. Run it for a small test first, then the full download. | `python osho_dl.py --dest "/path/to/drive/OSHO Discourses" --lang hindi` |
| `monitor.py` | Shows live progress, speed and estimated time left while `osho_dl.py` runs. Read-only. | Optional. Run in a second terminal tab. | `python monitor.py --dest "/path/to/drive/OSHO Discourses"` |
| `probe.py` to `probe6.py` | Early exploration scripts used to study how the site is built. | Not needed. Safe to leave out of the repository. | n/a |

Both `osho_dl.py` and `monitor.py` read `probe_output/catalog.json`, so always run the scripts from the project folder.

### Options for `osho_dl.py`

| Option | Meaning |
|---|---|
| `--dest PATH` | Required. Folder to save into. Its parent folder (for example your mounted drive) must already exist. |
| `--lang hindi` / `english` / `both` | Which language to download. Default is `both`. |
| `--only TEXT` | Only series whose name contains this text. Useful for a small test. |

### Options for `monitor.py`

| Option | Meaning |
|---|---|
| `--dest PATH` | Required. Use the same folder you gave to `osho_dl.py`. |
| `--lang hindi` / `english` / `both` | Which language to track. Default is `both`. |
| `--interval N` | Seconds between refreshes. Default is 20. |

## Setup (once)

```bash
git clone <your-repo-url> oshoworld-downloader
cd oshoworld-downloader
python3 -m venv venv
source venv/bin/activate
pip install requests beautifulsoup4
```

Every time you open a new terminal, run `source venv/bin/activate` from the project folder before using the scripts.

## Steps to use

**1. Check the site's rules.** Open `https://oshoworld.com/robots.txt` and the Terms of Use page. Continue only if automated downloading is allowed.

**2. Build the catalog.**

```bash
python catalog.py
```

Wait for the `=== SUMMARY ===` block at the end. If your network drops it stops safely, and you can run the same command again to continue.

**3. Test with one small series.** Replace the path with your own folder.

```bash
python osho_dl.py --dest "/path/to/drive/OSHO Discourses" --lang hindi --only adhyatam
```

Play one file to confirm it works. Run the same command again: every line should say `already have it`, which proves resume works.

**4. Run the full download.**

```bash
python osho_dl.py --dest "/path/to/drive/OSHO Discourses" --lang both
```

You can press Ctrl+C at any time. Run the same command again to resume where you stopped.

**5. (Optional) Watch progress** in a second terminal tab:

```bash
cd oshoworld-downloader && source venv/bin/activate
python monitor.py --dest "/path/to/drive/OSHO Discourses"
```

**6. (Optional) Keep the laptop awake** during a long download:

```bash
systemd-inhibit --what=sleep:idle:handle-lid-switch --who="Downloader" --why="Long download" \
  python osho_dl.py --dest "/path/to/drive/OSHO Discourses" --lang both
```

The lock is released automatically when the download ends. Keep the charger plugged in and let the laptop breathe if the lid is closed.

## What you get

```
<dest>/
├── anomalies.md          overall report of every problem found
├── manifest.json         remembers verified files so re-runs are fast
├── Hindi/
│   └── <Series name>/
│       ├── STATUS.md     status of this series (written even when all is fine)
│       ├── 001 - <file>.mp3
│       └── ...
└── English/
    └── ...
```

### Reading `STATUS.md`

The first line of every series folder's `STATUS.md` is one of:

| Label | Meaning |
|---|---|
| ALL OK | Every expected episode is on disk and passed the checks. |
| ATTENTION NEEDED | Something is wrong. The file lists exactly what. |
| INCOMPLETE | The run was stopped before this series finished. Run the same command again. |
| COULD NOT CHECK | The episode list for this series could not be fetched. Nothing was downloaded for it. |

To list every series that is not fully OK:

```bash
grep -L "Overall: ALL OK" "/path/to/drive/OSHO Discourses/"*/*/STATUS.md
```

### Problems reported in `anomalies.md`

| Category | Meaning |
|---|---|
| Missing | The download failed after several retries. |
| Incomplete | A file has the wrong size or could not be verified. |
| Corrupt or suspect | The file does not look like audio. It is renamed to `.bad`, never deleted. |
| Extra | A file or folder that the site's list does not explain. Left untouched. |
| Series list problems | Site-side issues such as a missing episode number or a repeated one. |

## Safety notes

- The tool never deletes your files. Suspect files are renamed to `.bad`.
- Unfinished downloads are kept as `.part` files and are resumed on the next run.
- It refuses to start if the destination drive is not mounted, so files cannot silently land on the wrong disk.
- It stops cleanly when the disk is almost full.
- Use a fresh destination folder rather than an old folder that already contains files named differently.

## Troubleshooting

| Problem | What to do |
|---|---|
| `probe_output/catalog.json not found` | Run `catalog.py` first, from the project folder. |
| `... does not exist. Is the drive mounted?` | Mount the drive and check the path you passed to `--dest`. |
| `Network problem, stopped safely` | Check your connection or VPN, then run the same command again. |
| Certificate errors | Something on your network is intercepting HTTPS. Try another network. Do not disable certificate checking. |
| Everything suddenly fails | The site may have changed its structure. Run `catalog.py` again, and if that fails, the tool needs updating. |

## License

Add a `LICENSE` file of your choice (for example MIT) before publishing.
