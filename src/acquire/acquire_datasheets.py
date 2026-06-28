"""
Acquire component datasheet PDFs from reliable sources.

Default: manufacturer direct URLs (TI, ST) from a curated part list — no API key.
Optional: GitHub code search (set GITHUB_TOKEN and USE_GITHUB=1 or --github).
"""
import argparse
import json
import hashlib
import os
import sys
from pathlib import Path
from time import sleep

import requests
from dotenv import load_dotenv

# Load .env from project root
_REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_REPO_ROOT / ".env")

# Paths (relative to repo root when run as python src/acquire/acquire_datasheets.py)
OUT_DIR = _REPO_ROOT / "data" / "raw" / "datasheets"
META_LOG = _REPO_ROOT / "data" / "metadata" / "acquisition_log.jsonl"
PARTS_FILE = _REPO_ROOT / "data" / "metadata" / "datasheet_part_numbers.json"
DEFAULT_TARGET = 500

# Headers for direct PDF fetches (some servers require User-Agent)
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "MouserBot/1.0 (datasheet acquisition; +https://github.com)",
    "Accept": "application/pdf, */*",
})


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def is_pdf(content: bytes) -> bool:
    return len(content) >= 5 and content[:5] == b"%PDF-"


def count_pdfs() -> int:
    n = 0
    if not OUT_DIR.exists():
        return 0
    for p in OUT_DIR.iterdir():
        if not p.is_file():
            continue
        try:
            if is_pdf(p.read_bytes()):
                n += 1
        except Exception:
            pass
    return n


def load_existing_hashes() -> set:
    seen = set()
    if not META_LOG.exists():
        return seen
    with open(META_LOG, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if entry.get("sha256"):
                    seen.add(entry["sha256"])
            except json.JSONDecodeError:
                pass
    return seen


def load_seen_urls_and_parts():
    """Return (seen_urls, seen_suggested_names) from the acquisition log so we skip re-downloading."""
    seen_urls = set()
    seen_parts = set()
    if not META_LOG.exists():
        return seen_urls, seen_parts
    with open(META_LOG, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if entry.get("url"):
                    seen_urls.add(entry["url"])
                # filename is like "hash_ti_lm358.pdf" -> part name "ti_lm358.pdf"
                fn = entry.get("filename") or ""
                if "_" in fn:
                    seen_parts.add(fn.split("_", 1)[1])
            except json.JSONDecodeError:
                pass
    return seen_urls, seen_parts


def clean_non_pdfs_and_rewrite_log() -> None:
    """Remove non-PDF files from OUT_DIR and rewrite META_LOG to only list real PDFs."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    valid_entries = []
    removed = 0
    for p in list(OUT_DIR.iterdir()):
        if not p.is_file():
            continue
        try:
            content = p.read_bytes()
            if not is_pdf(content):
                p.unlink()
                removed += 1
                continue
            h = sha256(content)
            valid_entries.append({
                "source_type": "datasheet",
                "filename": p.name,
                "url": "",
                "sha256": h,
            })
        except Exception:
            try:
                p.unlink()
                removed += 1
            except Exception:
                pass
    if removed:
        print(f"🗑️  Removed {removed} non-PDF file(s).")
    META_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(META_LOG, "w") as f:
        for e in valid_entries:
            f.write(json.dumps(e) + "\n")
    print(f"📋 Log has {len(valid_entries)} PDF entries.")


def log_metadata(entry: dict) -> None:
    with open(META_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def build_manufacturer_urls():
    """Return list of (url, suggested_filename)."""
    if not PARTS_FILE.exists():
        print(f"⚠️  No part list at {PARTS_FILE}; run manufacturer acquirer only with seed file.")
        return []
    with open(PARTS_FILE, "r") as f:
        data = json.load(f)
    out = []
    for part in data.get("ti", []):
        part_lower = part.strip().lower()
        if not part_lower:
            continue
        url = f"https://www.ti.com/lit/ds/symlink/{part_lower}.pdf"
        out.append((url, f"ti_{part_lower}.pdf"))
    for part in data.get("st", []):
        part_lower = part.strip().lower()
        if not part_lower:
            continue
        url = f"https://www.st.com/resource/en/datasheet/{part_lower}.pdf"
        out.append((url, f"st_{part_lower}.pdf"))
    return out


# Connect 5s, read 20s for TI (reliable). ST is skipped — st.com blocks or times out for scripts.
MANUFACTURER_TIMEOUT = (5, 20)


def acquire_from_manufacturers(seen_hashes: set, seen_urls: set, seen_parts: set, target: int) -> int:
    """Download from TI direct URLs only (ST skipped — unreliable from scripts). Skips URLs/parts already in log."""
    all_urls = build_manufacturer_urls()
    if not all_urls:
        return 0
    # Only attempt TI; st.com rarely serves PDFs to scripts (cookie/geo/timeout)
    ti_urls = [(u, n) for u, n in all_urls if "ti.com" in u]
    to_attempt = [(u, n) for u, n in ti_urls if u not in seen_urls and n not in seen_parts]
    skipped_log = len(ti_urls) - len(to_attempt)
    skipped_st = len(all_urls) - len(ti_urls)
    print(f"📥 TI only: {len(ti_urls)} URLs (ST skipped — {skipped_st} URLs not attempted)")
    if skipped_log:
        print(f"   Skipping {skipped_log} already in log. Attempting {len(to_attempt)} remaining.")
    added = 0
    for url, suggested_name in to_attempt:
        if count_pdfs() >= target:
            break
        try:
            r = SESSION.get(url, timeout=MANUFACTURER_TIMEOUT, stream=True)
            if r.status_code == 429:
                print("⏳ Rate limited; waiting 30s...")
                sleep(30)
                r = SESSION.get(url, timeout=MANUFACTURER_TIMEOUT, stream=True)
            if r.status_code != 200:
                r.close()
                continue
            ct = (r.headers.get("Content-Type") or "").lower()
            if "pdf" not in ct and "octet-stream" not in ct:
                r.close()
                continue
            content = r.content
            if not is_pdf(content):
                continue
            h = sha256(content)
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            fname = f"{h[:12]}_{suggested_name}"
            out_path = OUT_DIR / fname
            with open(out_path, "wb") as f:
                f.write(content)
            log_metadata({
                "source_type": "datasheet",
                "source": "manufacturer_direct",
                "filename": fname,
                "url": url,
                "sha256": h,
            })
            added += 1
            print(f"✅ [{count_pdfs()}/{target}] {fname}")
        except requests.RequestException:
            pass
        except Exception as e:
            print(f"❌ {url}: {e}")
        sleep(0.3)
    print(f"   Manufacturer run done. PDFs now: {count_pdfs()}")
    return added


def acquire_from_github(seen_hashes: set, target: int) -> int:
    """Download from GitHub code search (requires GITHUB_TOKEN). Returns number of new PDFs saved."""
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("⚠️  GITHUB_TOKEN not set; skipping GitHub source.")
        return 0
    headers = {"Authorization": f"token {token}"}
    queries = [
        "filename:datasheet IMU pdf",
        "filename:datasheet accelerometer pdf",
        "filename:datasheet ADC pdf",
        "filename:datasheet BLE pdf",
        "filename:datasheet battery pdf",
        "filename:datasheet MCU pdf",
        "filename:datasheet microcontroller pdf",
        "filename:datasheet sensor pdf",
    ]
    added = 0
    for query in queries:
        if count_pdfs() >= target:
            break
        page = 1
        while True:
            url = f"https://api.github.com/search/code?q={query}&per_page=100&page={page}"
            try:
                resp = requests.get(url, headers=headers, timeout=15)
                if resp.status_code == 429:
                    print("⏳ GitHub rate limited; waiting 60s...")
                    sleep(60)
                    continue
                resp.raise_for_status()
            except requests.RequestException as e:
                print(f"❌ GitHub: {e}")
                break
            data = resp.json()
            items = data.get("items") or []
            if not items:
                break
            for item in items:
                path = (item.get("path") or item.get("name") or "").lower()
                if not path.endswith(".pdf"):
                    continue
                raw_url = (
                    item["html_url"]
                    .replace("github.com", "raw.githubusercontent.com")
                    .replace("/blob/", "/")
                )
                try:
                    content = SESSION.get(raw_url, timeout=15).content
                    if not is_pdf(content):
                        continue
                    h = sha256(content)
                    if h in seen_hashes:
                        continue
                    seen_hashes.add(h)
                    base = raw_url.split("/")[-1] or "datasheet.pdf"
                    if not base.lower().endswith(".pdf"):
                        base = base + ".pdf"
                    fname = f"{h[:12]}_{base}"
                    out_path = OUT_DIR / fname
                    with open(out_path, "wb") as f:
                        f.write(content)
                    log_metadata({
                        "source_type": "datasheet",
                        "source": "github",
                        "filename": fname,
                        "url": raw_url,
                        "sha256": h,
                    })
                    added += 1
                    print(f"✅ [{count_pdfs()}/{target}] {fname}")
                    if count_pdfs() >= target:
                        break
                except Exception as e:
                    print(f"❌ {raw_url}: {e}")
                sleep(1)
            if page * 100 >= min(data.get("total_count", 0), 1000):
                break
            page += 1
            sleep(2)
    return added


def main():
    parser = argparse.ArgumentParser(description="Acquire datasheet PDFs (manufacturer direct + optional GitHub).")
    parser.add_argument("--target", type=int, default=DEFAULT_TARGET, help=f"Target number of PDFs (default {DEFAULT_TARGET})")
    parser.add_argument("--github", action="store_true", help="Also use GitHub code search (needs GITHUB_TOKEN)")
    parser.add_argument("--no-clean", action="store_true", help="Do not remove existing non-PDF files")
    args = parser.parse_args()
    target = args.target

    if not args.no_clean:
        clean_non_pdfs_and_rewrite_log()
    seen_hashes = load_existing_hashes()
    seen_urls, seen_parts = load_seen_urls_and_parts()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1) Manufacturer direct (reliable, no API key); skips URLs/parts already in log
    acquire_from_manufacturers(seen_hashes, seen_urls, seen_parts, target)

    # 2) GitHub if requested and still under target
    if (args.github or os.getenv("USE_GITHUB")) and count_pdfs() < target:
        print("\n🔍 Using GitHub code search (GITHUB_TOKEN)...")
        acquire_from_github(seen_hashes, target)

    print(f"\n✅ Done. PDF datasheets: {count_pdfs()}")


if __name__ == "__main__":
    main()
