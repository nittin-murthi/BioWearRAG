# Import standard libraries
import csv
import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

MANIFEST_PATH = PROJECT_ROOT / "data" / "papers_electrodes" / "manifest.csv"
PDF_DIR = PROJECT_ROOT / "data" / "papers_electrodes" / "pdfs"
STATUS_PATH = PROJECT_ROOT / "data" / "papers_electrodes" / "download_status.json"


def _download_pdf(url: str, dest_path: Path, timeout: int = 30) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/pdf,*/*",
    }
    request = Request(url, headers=headers)
    with urlopen(request, timeout=timeout) as response:
        data = response.read()
    dest_path.write_bytes(data)


def download_from_manifest(manifest_path: Path) -> dict:
    results = {}
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    with open(manifest_path, "r", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            paper_id = row["paper_id"].strip()
            pdf_url = row["pdf_url"].strip()
            dest_path = PDF_DIR / f"{paper_id}.pdf"

            if dest_path.exists():
                results[paper_id] = {
                    "status": "skipped",
                    "path": str(dest_path),
                    "url": pdf_url,
                }
                continue

            try:
                _download_pdf(pdf_url, dest_path)
                results[paper_id] = {
                    "status": "downloaded",
                    "path": str(dest_path),
                    "url": pdf_url,
                }
            except (HTTPError, URLError, TimeoutError) as exc:
                results[paper_id] = {
                    "status": "failed",
                    "path": str(dest_path),
                    "url": pdf_url,
                    "error": str(exc),
                }

    return results


if __name__ == "__main__":
    status = download_from_manifest(MANIFEST_PATH)
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STATUS_PATH, "w") as f:
        json.dump(status, f, indent=2)

    print("\nElectrode paper download status:\n")
    for paper_id, info in status.items():
        line = f"{paper_id}: {info['status']}"
        if info.get("error"):
            line += f" — {info['error']}"
        print(line)
