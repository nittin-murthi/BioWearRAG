# Import standard library for file paths
from pathlib import Path

# Import json for saving parsed output
import json

# Import PyMuPDF for PDF text extraction
import fitz  # pip install pymupdf

_REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_DATASHEETS_DIR = _REPO_ROOT / "data" / "raw" / "datasheets"
PARSED_DATASHEETS_DIR = _REPO_ROOT / "data" / "parsed" / "datasheets"


def _source_id_from_filename(name: str) -> str:
    """e.g. fd02123e00ab_ti_ads1192.pdf -> ti_ads1192; myfile.pdf -> myfile"""
    stem = Path(name).stem
    if "_ti_" in stem:
        return "ti_" + stem.split("_ti_", 1)[1].lower()
    if "_st_" in stem:
        return "st_" + stem.split("_st_", 1)[1].lower()
    return stem.lower()


def parse_datasheet_pdf(pdf_path, output_dir=None) -> dict:
    """
    Parse a datasheet PDF into raw text per page.

    Parameters:
        pdf_path: Path or str to datasheet PDF
        output_dir: Optional directory to save parsed JSON (default: data/parsed/datasheets)

    Returns:
        dict: Parsed datasheet contents (doc_id, source_id, file_name, num_pages, pages)
    """
    pdf_path = Path(pdf_path)
    output_dir = Path(output_dir) if output_dir else PARSED_DATASHEETS_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    pages = []
    for page_index in range(len(doc)):
        page = doc.load_page(page_index)
        text = page.get_text("text")
        pages.append({"page_number": page_index + 1, "text": text})
    doc.close()

    doc_id = pdf_path.stem.lower()
    source_id = _source_id_from_filename(pdf_path.name)
    parsed_datasheet = {
        "doc_id": doc_id,
        "source_id": source_id,
        "file_name": pdf_path.name,
        "num_pages": len(pages),
        "pages": pages,
    }

    output_path = output_dir / f"{doc_id}.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(parsed_datasheet, f, indent=2, ensure_ascii=False)
    return parsed_datasheet


def parse_all_datasheets(pdf_dir=None, output_dir=None):
    """Parse all PDFs in pdf_dir (default: data/raw/datasheets) to output_dir (default: data/parsed/datasheets)."""
    pdf_dir = Path(pdf_dir) if pdf_dir else RAW_DATASHEETS_DIR
    output_dir = Path(output_dir) if output_dir else PARSED_DATASHEETS_DIR
    if not pdf_dir.exists():
        return []
    pdfs = list(pdf_dir.glob("*.pdf"))
    parsed = []
    for i, p in enumerate(pdfs, 1):
        try:
            out = parse_datasheet_pdf(p, output_dir)
            parsed.append(out)
            print(f"  [{i}/{len(pdfs)}] {out['source_id']} ({out['num_pages']} pages)")
        except Exception as e:
            print(f"  [{i}/{len(pdfs)}] {p.name}: {e}")
    return parsed


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "all":
        print("Parsing all datasheets in data/raw/datasheets...")
        parse_all_datasheets()
    else:
        first_pdf = next(RAW_DATASHEETS_DIR.glob("*.pdf"), None) if RAW_DATASHEETS_DIR.exists() else None
        if not first_pdf:
            raw = Path("data/raw/datasheets")
            first_pdf = next(raw.glob("*.pdf"), None) if raw.exists() else None
        if first_pdf:
            parse_datasheet_pdf(first_pdf, output_dir=str(PARSED_DATASHEETS_DIR))
        else:
            print("No PDFs found in data/raw/datasheets. Run with 'all' to parse all.")