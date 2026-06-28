"""
Acquire fabrication sources: techniques, equipment, processes, standards, guides, tutorials.

Fetches every URL in data/metadata/fabrication_sources_config.json, saves PDFs or
extracts text from HTML, logs to fabrication_acquisition_log.jsonl. Uses checkpoint
so it can resume; retries on failure and does not stop until all sources are tried.

Run: python src/acquire/acquire_fabrication_sources.py
     python src/acquire/acquire_fabrication_sources.py --config path/to/config.json
"""

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

_REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = _REPO_ROOT / "data" / "metadata" / "fabrication_sources_config.json"
OUT_BASE = _REPO_ROOT / "data" / "raw" / "fabrication_sources"
LOG_PATH = _REPO_ROOT / "data" / "metadata" / "fabrication_acquisition_log.jsonl"

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "FabricationAcquisition/1.0 (research; +https://github.com)",
    "Accept": "text/html,application/pdf,application/xhtml+xml,*/*;q=0.8",
})
TIMEOUT = 45
MAX_RETRIES = 5
RETRY_DELAY = 2.0


def slug_from_url(url: str, title: str = "") -> str:
    """Produce a filesystem-safe slug (no path separators, no empty)."""
    try:
        p = urlparse(url)
        path = (p.netloc or "") + (p.path or "").strip("/")
    except Exception:
        path = url
    # Only alphanumeric, underscore, hyphen; no dots or slashes (avoid path issues)
    path = re.sub(r"[^\w\-]", "_", path)[:100]
    if not path.strip("_"):
        path = hashlib.md5(url.encode()).hexdigest()[:16]
    if title:
        t = re.sub(r"[^\w\-]", "_", title)[:50].strip("_")
        if t:
            path = t + "_" + path[:60]
    slug = (path or hashlib.md5(url.encode()).hexdigest()[:12]).strip("_") or "unknown"
    return slug


def html_to_text(html: str) -> str:
    """Extract main text from HTML without BeautifulSoup."""
    if not html or not html.strip():
        return ""
    # Drop script/style
    html = re.sub(r"<script[^>]*>[\s\S]*?</script>", " ", html, flags=re.I)
    html = re.sub(r"<style[^>]*>[\s\S]*?</style>", " ", html, flags=re.I)
    # Replace block elements with newlines
    for tag in ("br", "p", "div", "h1", "h2", "h3", "h4", "li", "tr"):
        html = re.sub(rf"<{tag}[^>]*>", "\n", html, flags=re.I)
    # Remove all remaining tags
    html = re.sub(r"<[^>]+>", " ", html)
    # Decode common entities
    html = html.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    # Normalize whitespace
    text = re.sub(r"\s+", " ", html).strip()
    return text[:2_000_000]  # Cap size


def load_config(path: Path) -> list:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("sources", [])


def load_done_urls() -> set:
    done = set()
    if not LOG_PATH.exists():
        return done
    with open(LOG_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if entry.get("status") == "ok" and entry.get("url"):
                    done.add(entry["url"].rstrip("/"))
            except json.JSONDecodeError:
                pass
    return done


def log_entry(entry: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def fetch_and_save(url: str, category: str, title: str) -> dict:
    """Fetch URL; save as PDF or extracted text. Returns log entry."""
    url_norm = url.rstrip("/")
    slug = slug_from_url(url_norm, title)
    # Sanitize category to a single path segment
    category_safe = re.sub(r"[^\w\-]", "_", (category or "guides").strip())[:50] or "guides"
    out_dir = OUT_BASE / category_safe
    out_dir.mkdir(parents=True, exist_ok=True)

    for attempt in range(MAX_RETRIES):
        try:
            r = SESSION.get(url_norm, timeout=TIMEOUT, allow_redirects=True)
            r.raise_for_status()
            ct = (r.headers.get("Content-Type") or "").lower()
            if "pdf" in ct or url_norm.lower().endswith(".pdf"):
                out_path = out_dir / f"{slug}.pdf"
                out_path.write_bytes(r.content)
                log_entry({
                    "url": url_norm,
                    "category": category,
                    "title": title,
                    "path": str(out_path),
                    "status": "ok",
                    "format": "pdf",
                    "bytes": len(r.content),
                })
                return {"status": "ok", "path": str(out_path)}
            # HTML
            text = html_to_text(r.text)
            if not text.strip():
                log_entry({
                    "url": url_norm,
                    "category": category,
                    "title": title,
                    "status": "skip",
                    "reason": "empty_text",
                })
                return {"status": "skip", "reason": "empty_text"}
            out_path = out_dir / f"{slug}.txt"
            out_path.write_text(text, encoding="utf-8")
            log_entry({
                "url": url_norm,
                "category": category,
                "title": title,
                "path": str(out_path),
                "status": "ok",
                "format": "txt",
                "chars": len(text),
            })
            return {"status": "ok", "path": str(out_path)}
        except requests.exceptions.RequestException as e:
            if attempt == MAX_RETRIES - 1:
                log_entry({
                    "url": url_norm,
                    "category": category,
                    "title": title,
                    "status": "fail",
                    "error": str(e)[:500],
                })
                return {"status": "fail", "error": str(e)}
            time.sleep(RETRY_DELAY * (attempt + 1))
        except Exception as e:
            log_entry({
                "url": url_norm,
                "category": category,
                "title": title,
                "status": "fail",
                "error": str(e)[:500],
            })
            return {"status": "fail", "error": str(e)}
    return {"status": "fail", "error": "max_retries"}


def main():
    ap = argparse.ArgumentParser(description="Acquire fabrication sources from curated URL list; does not stop until all tried.")
    ap.add_argument("--config", type=Path, default=CONFIG_PATH, help="JSON config with 'sources' list (url, category, title)")
    ap.add_argument("--dry-run", action="store_true", help="Print URLs only, do not fetch")
    args = ap.parse_args()

    if not args.config.exists():
        print(f"Config not found: {args.config}")
        print("Create data/metadata/fabrication_sources_config.json with a 'sources' list.")
        sys.exit(1)

    # Ensure output and log dirs exist before any fetch
    OUT_BASE.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    sources = load_config(args.config)
    done = load_done_urls()
    todo = [
        s for s in sources
        if (s.get("url") or "").strip().startswith("http") and (s.get("url") or "").strip().rstrip("/") not in done
    ]

    print(f"Fabrication source acquisition")
    print(f"  Config: {args.config}")
    print(f"  Output: {OUT_BASE}")
    print(f"  Log:    {LOG_PATH}")
    print(f"  Total in config: {len(sources)}  |  Already done: {len(done)}  |  To do: {len(todo)}")
    if args.dry_run:
        for s in todo:
            print(f"  Would fetch: {s.get('url')} [{s.get('category')}]")
        return

    if not todo:
        print("Nothing left to acquire. Add more URLs to the config to continue.")
        return

    ok = fail = skip = 0
    for i, s in enumerate(todo, 1):
        url = (s.get("url") or "").strip()
        if not url:
            continue
        category = (s.get("category") or "guides").strip() or "guides"
        title = (s.get("title") or "").strip()
        print(f"  [{i}/{len(todo)}] {category}: {title or url[:60]}...")
        result = fetch_and_save(url, category, title)
        if result.get("status") == "ok":
            ok += 1
            print(f"    -> saved {result.get('path', '')}")
        elif result.get("status") == "skip":
            skip += 1
        else:
            fail += 1
            print(f"    -> fail: {result.get('error', '')[:80]}")
        time.sleep(0.5)  # Be polite

    print(f"\nDone. ok={ok} skip={skip} fail={fail}")


if __name__ == "__main__":
    main()
