"""
Chunk parsed datasheet JSONs for retrieval.

Reads from data/parsed/datasheets/*.json (output of parse_datasheets.py).
Produces data/chunks/datasheets_all_chunks.jsonl with chunk_id, source_id, page_number,
section_path (e.g. "Page 5"), text, collection="datasheets" for embed + Qdrant.
"""

import json
import re
from pathlib import Path
from typing import Dict, List

try:
    import tiktoken
    _TOKENIZER = tiktoken.get_encoding("cl100k_base")
except ImportError:
    _TOKENIZER = None

BASE_DIR = Path(__file__).resolve().parents[2]
PARSED_DATASHEETS_DIR = BASE_DIR / "data" / "parsed" / "datasheets"
CHUNKS_DIR = BASE_DIR / "data" / "chunks"
DATASHEETS_JSONL = CHUNKS_DIR / "datasheets_all_chunks.jsonl"

MAX_TOKENS = 850
OVERLAP_TOKENS = 120


def count_tokens(text: str) -> int:
    if _TOKENIZER:
        return len(_TOKENIZER.encode(text))
    return int(len(text.split()) * 1.33)


def chunk_with_overlap(
    text: str,
    max_tokens: int,
    overlap_tokens: int,
    section_path: str,
    base_meta: Dict,
) -> List[Dict]:
    chunks = []
    sentences = re.split(r'(?<=[.!?])\s+', text)
    current_chunk = []
    current_tokens = 0
    for sentence in sentences:
        st = count_tokens(sentence)
        if current_tokens + st > max_tokens and current_chunk:
            chunk_text = " ".join(current_chunk)
            chunks.append({
                "text": chunk_text,
                "token_count": current_tokens,
                "section_path": section_path,
                **base_meta,
            })
            overlap_text = " ".join(current_chunk[-5:])
            ot = count_tokens(overlap_text)
            if ot <= overlap_tokens:
                current_chunk = [overlap_text, sentence]
                current_tokens = count_tokens(" ".join(current_chunk))
            else:
                current_chunk = [sentence]
                current_tokens = st
        else:
            current_chunk.append(sentence)
            current_tokens += st
    if current_chunk:
        chunk_text = " ".join(current_chunk)
        chunks.append({
            "text": chunk_text,
            "token_count": count_tokens(chunk_text),
            "section_path": section_path,
            **base_meta,
        })
    return chunks


def chunk_datasheet(doc: Dict) -> List[Dict]:
    doc_id = doc.get("doc_id", "")
    source_id = doc.get("source_id", doc_id)
    pages = doc.get("pages", [])
    all_chunks = []
    chunk_idx = 0
    for p in pages:
        page_num = p.get("page_number", 0)
        text = (p.get("text") or "").strip()
        if not text:
            continue
        section_path = f"Page {page_num}"
        base_meta = {
            "doc_id": doc_id,
            "source_id": source_id,
            "paper_id": source_id,
            "page_number": page_num,
            "collection": "datasheets",
            "title": doc.get("file_name", ""),
            "year": None,
            "venue": "",
            "doi": None,
            "pmid": None,
            "keywords": None,
        }
        n_tokens = count_tokens(text)
        if n_tokens <= MAX_TOKENS:
            all_chunks.append({
                "chunk_id": f"{doc_id}_p{page_num}_{chunk_idx:04d}",
                "text": text,
                "token_count": n_tokens,
                "section_path": section_path,
                **base_meta,
            })
            chunk_idx += 1
        else:
            sub_chunks = chunk_with_overlap(text, MAX_TOKENS, OVERLAP_TOKENS, section_path, base_meta)
            for c in sub_chunks:
                c["chunk_id"] = f"{doc_id}_p{page_num}_{chunk_idx:04d}"
                chunk_idx += 1
                all_chunks.append(c)
    return all_chunks


def run():
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    if not PARSED_DATASHEETS_DIR.exists():
        print(f"Parsed datasheets dir not found: {PARSED_DATASHEETS_DIR}")
        return 0
    json_files = list(PARSED_DATASHEETS_DIR.glob("*.json"))
    total = 0
    with open(DATASHEETS_JSONL, "w", encoding="utf-8") as out:
        for i, path in enumerate(json_files, 1):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    doc = json.load(f)
            except Exception as e:
                print(f"  [{i}/{len(json_files)}] {path.name}: {e}")
                continue
            chunks = chunk_datasheet(doc)
            for c in chunks:
                out.write(json.dumps(c, ensure_ascii=False) + "\n")
                total += 1
            if (i % 50) == 0 or i == len(json_files):
                print(f"  [{i}/{len(json_files)}] {doc.get('source_id', path.stem)} -> {len(chunks)} chunks (total so far: {total})")
    print(f"Wrote {total} chunks to {DATASHEETS_JSONL}")
    return total


if __name__ == "__main__":
    run()
