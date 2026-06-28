"""
Parse all PDFs in data/papers/pdfs with GROBID and write TEI XML to data/papers/parsed_tei.
Skips PDFs that already have a corresponding .tei.xml. Uses same API as electrode papers parser.
"""

import json
import os
import sys
from pathlib import Path
from typing import Optional

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

PDF_DIR = PROJECT_ROOT / "data" / "papers" / "pdfs"
PARSED_DIR = PROJECT_ROOT / "data" / "papers" / "parsed_tei"
STATUS_PATH = PROJECT_ROOT / "data" / "papers" / "parse_status.json"

GROBID_SERVER = os.getenv("GROBID_SERVER", "http://localhost:8070")
GROBID_TIMEOUT = 60


def _check_grobid_server() -> bool:
    try:
        response = requests.get(f"{GROBID_SERVER}/api/isalive", timeout=5)
        return response.status_code == 200
    except Exception:
        return False


def _parse_pdf_to_tei(pdf_path: Path) -> Optional[bytes]:
    with open(pdf_path, "rb") as pdf_file:
        files = {"input": (pdf_path.name, pdf_file, "application/pdf")}
        params = {
            "generateIDs": "1",
            "consolidateHeader": "1",
            "consolidateCitations": "1",
            "includeRawCitations": "1",
            "includeRawAffiliations": "1",
            "teiCoordinates": "1",
            "segmentSentences": "1",
        }
        api_url = f"{GROBID_SERVER}/api/processFulltextDocument"
        response = requests.post(api_url, files=files, params=params, timeout=GROBID_TIMEOUT)
        if response.status_code != 200:
            return None
        return response.content


def parse_all_pdfs(pdf_dir: Path, parsed_dir: Path) -> dict:
    if not pdf_dir.exists():
        raise FileNotFoundError(f"PDF directory not found: {pdf_dir}")

    parsed_dir.mkdir(parents=True, exist_ok=True)
    status = {}
    pdfs = sorted(pdf_dir.glob("*.pdf"))

    for i, pdf_path in enumerate(pdfs, 1):
        paper_id = pdf_path.stem
        tei_path = parsed_dir / f"{paper_id}.tei.xml"

        if tei_path.exists():
            status[paper_id] = {"status": "skipped", "path": str(tei_path)}
            if i % 100 == 0 or i == len(pdfs):
                print(f"  [{i}/{len(pdfs)}] {paper_id}: skipped")
            continue

        tei_xml = _parse_pdf_to_tei(pdf_path)
        if not tei_xml:
            status[paper_id] = {"status": "failed", "path": str(tei_path)}
            print(f"  [{i}/{len(pdfs)}] {paper_id}: failed")
            continue

        tei_path.write_bytes(tei_xml)
        status[paper_id] = {"status": "parsed", "path": str(tei_path)}
        if i % 50 == 0 or i == len(pdfs):
            print(f"  [{i}/{len(pdfs)}] {paper_id}: parsed")

    return status


if __name__ == "__main__":
    if not _check_grobid_server():
        print("\nERROR: GROBID server not available.")
        print("Start with: docker run --rm -p 8070:8070 lfoppiano/grobid:0.8.0")
        sys.exit(1)

    print(f"\nParsing PDFs in {PDF_DIR}")
    print(f"Output: {PARSED_DIR}\n")
    status = parse_all_pdfs(PDF_DIR, PARSED_DIR)

    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STATUS_PATH, "w") as f:
        json.dump(status, f, indent=2)

    n_parsed = sum(1 for s in status.values() if s["status"] == "parsed")
    n_skipped = sum(1 for s in status.values() if s["status"] == "skipped")
    n_failed = sum(1 for s in status.values() if s["status"] == "failed")
    print("\nGROBID parsing summary:")
    print(f"  parsed:  {n_parsed}")
    print(f"  skipped: {n_skipped}")
    print(f"  failed:  {n_failed}")
    print(f"\nStatus written to {STATUS_PATH}")
