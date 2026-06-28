# Import standard libraries
import csv
import json
import os
import sys
from pathlib import Path
from typing import Optional

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

MANIFEST_PATH = PROJECT_ROOT / "data" / "papers_electrodes" / "manifest.csv"
PDF_DIR = PROJECT_ROOT / "data" / "papers_electrodes" / "pdfs"
PARSED_DIR = PROJECT_ROOT / "data" / "papers_electrodes" / "parsed_tei"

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


def parse_all_pdfs(manifest_path: Path) -> dict:
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    PARSED_DIR.mkdir(parents=True, exist_ok=True)
    status = {}

    with open(manifest_path, "r", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            paper_id = row["paper_id"].strip()
            pdf_path = PDF_DIR / f"{paper_id}.pdf"
            tei_path = PARSED_DIR / f"{paper_id}.tei.xml"

            if not pdf_path.exists():
                status[paper_id] = {"status": "missing_pdf", "path": str(pdf_path)}
                continue

            if tei_path.exists():
                status[paper_id] = {"status": "skipped", "path": str(tei_path)}
                continue

            tei_xml = _parse_pdf_to_tei(pdf_path)
            if not tei_xml:
                status[paper_id] = {"status": "failed", "path": str(tei_path)}
                continue

            tei_path.write_bytes(tei_xml)
            status[paper_id] = {"status": "parsed", "path": str(tei_path)}

    return status


if __name__ == "__main__":
    if not _check_grobid_server():
        print("\nERROR: GROBID server not available.")
        print("Start with: docker run --rm -p 8070:8070 lfoppiano/grobid:0.8.0")
        sys.exit(1)

    status = parse_all_pdfs(MANIFEST_PATH)
    print("\nGROBID parsing status:\n")
    for paper_id, info in status.items():
        print(f"{paper_id}: {info['status']}")
