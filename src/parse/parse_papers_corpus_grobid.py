# Import standard libraries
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


def parse_all_pdfs(limit: int | None = None) -> dict:
    if not PDF_DIR.exists():
        raise FileNotFoundError(f"PDF directory not found: {PDF_DIR}")

    PARSED_DIR.mkdir(parents=True, exist_ok=True)
    status = {}

    pdf_paths = sorted(PDF_DIR.glob("*.pdf"))
    if limit is not None:
        pdf_paths = pdf_paths[:limit]

    for pdf_path in pdf_paths:
        paper_id = pdf_path.stem
        tei_path = PARSED_DIR / f"{paper_id}.tei.xml"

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

    limit = None
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        limit = int(sys.argv[1])

    status = parse_all_pdfs(limit=limit)
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STATUS_PATH, "w") as f:
        json.dump(status, f, indent=2)

    print("\nGROBID parsing status:\n")
    for paper_id, info in status.items():
        print(f"{paper_id}: {info['status']}")
