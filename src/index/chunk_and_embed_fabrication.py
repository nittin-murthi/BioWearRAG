"""
Chunk fabrication sources (data/raw/fabrication_sources/) and embed into Qdrant.

Reads .txt and .pdf from fabrication_sources, chunks with token-aware splitting,
writes data/chunks/fabrication_all_chunks.jsonl, then embeds and upserts to
biomedical_wearables_chunks with collection=fabrication_methods.
Run: python src/index/chunk_and_embed_fabrication.py
"""

import json
import re
import sys
from pathlib import Path
from typing import Dict, List

try:
    import tiktoken
    _TOKENIZER = tiktoken.get_encoding("cl100k_base")
except ImportError:
    _TOKENIZER = None

try:
    import fitz
except ImportError:
    fitz = None

BASE_DIR = Path(__file__).resolve().parents[2]
FAB_SOURCES_DIR = BASE_DIR / "data" / "raw" / "fabrication_sources"
CHUNKS_DIR = BASE_DIR / "data" / "chunks"
FAB_JSONL = CHUNKS_DIR / "fabrication_all_chunks.jsonl"
FAB_CHECKPOINT = CHUNKS_DIR / ".embedding_checkpoint_fabrication.json"

MAX_TOKENS = 850
OVERLAP_TOKENS = 120
MAX_EMBED_CHARS = 2048


def count_tokens(text: str) -> int:
    if _TOKENIZER:
        return len(_TOKENIZER.encode(text))
    return int(len(text.split()) * 1.33)


def chunk_with_overlap(text: str, max_tokens: int, overlap_tokens: int, section_path: str, base_meta: Dict) -> List[Dict]:
    chunks = []
    sentences = re.split(r'(?<=[.!?])\s+', text)
    current_chunk = []
    current_tokens = 0
    for sentence in sentences:
        st = count_tokens(sentence)
        if current_tokens + st > max_tokens and current_chunk:
            chunk_text = " ".join(current_chunk)
            chunks.append({"text": chunk_text, "token_count": current_tokens, "section_path": section_path, **base_meta})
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
        chunks.append({"text": chunk_text, "token_count": count_tokens(chunk_text), "section_path": section_path, **base_meta})
    return chunks


def read_file_text(path: Path) -> str:
    if path.suffix.lower() == ".txt":
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return path.read_text(encoding="latin-1")
    if path.suffix.lower() == ".pdf" and fitz:
        doc = fitz.open(path)
        parts = []
        for i in range(len(doc)):
            parts.append(doc.load_page(i).get_text("text"))
        doc.close()
        return "\n\n".join(parts)
    return ""


def chunk_doc(doc_id: str, source_id: str, category: str, text: str, title: str) -> List[Dict]:
    text = (text or "").strip()
    if not text:
        return []
    section_path = category
    base_meta = {
        "doc_id": doc_id,
        "source_id": source_id,
        "paper_id": source_id,
        "page_number": 1,
        "collection": "fabrication_methods",
        "title": title or doc_id,
        "year": None,
        "venue": "",
        "doi": None,
        "pmid": None,
        "keywords": None,
    }
    all_chunks = []
    chunk_idx = 0
    n_tokens = count_tokens(text)
    if n_tokens <= MAX_TOKENS:
        all_chunks.append({
            "chunk_id": f"fab_{doc_id}_{chunk_idx:04d}",
            "text": text,
            "token_count": n_tokens,
            "section_path": section_path,
            **base_meta,
        })
    else:
        for c in chunk_with_overlap(text, MAX_TOKENS, OVERLAP_TOKENS, section_path, base_meta):
            c["chunk_id"] = f"fab_{doc_id}_{chunk_idx:04d}"
            chunk_idx += 1
            all_chunks.append(c)
    return all_chunks


def run_chunk():
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    if not FAB_SOURCES_DIR.exists():
        print(f"Fabrication sources dir not found: {FAB_SOURCES_DIR}")
        return 0
    files = list(FAB_SOURCES_DIR.rglob("*.txt")) + list(FAB_SOURCES_DIR.rglob("*.pdf"))
    if not files:
        print("No .txt or .pdf files in fabrication_sources.")
        return 0
    total = 0
    with open(FAB_JSONL, "w", encoding="utf-8") as out:
        for path in files:
            try:
                text = read_file_text(path)
            except Exception as e:
                print(f"  Skip {path.name}: {e}")
                continue
            rel = path.relative_to(FAB_SOURCES_DIR)
            category = rel.parts[0] if len(rel.parts) > 1 else "guides"
            doc_id = path.stem[:80].replace(" ", "_")
            source_id = f"{category}_{doc_id}"
            title = path.stem.replace("_", " ")[:100]
            chunks = chunk_doc(doc_id, source_id, category, text, title)
            for c in chunks:
                out.write(json.dumps(c, ensure_ascii=False) + "\n")
                total += 1
            print(f"  {category}/{path.name[:50]} -> {len(chunks)} chunks")
    print(f"Wrote {total} chunks to {FAB_JSONL}")
    return total


def run_embed():
    try:
        from src.index.embed_chunks import (
            check_ollama_available,
            setup_qdrant_collection,
            embed_and_upload_chunks,
            QDRANT_URL,
            QDRANT_COLLECTION_NAME,
            EMBEDDING_DIMENSION,
        )
    except ImportError:
        from embed_chunks import (
            check_ollama_available,
            setup_qdrant_collection,
            embed_and_upload_chunks,
            QDRANT_URL,
            QDRANT_COLLECTION_NAME,
            EMBEDDING_DIMENSION,
        )
    from qdrant_client import QdrantClient

    if not FAB_JSONL.exists():
        print(f"Chunks file not found: {FAB_JSONL}. Run chunk step first.")
        return
    chunks = []
    with open(FAB_JSONL, "r", encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            text = (c.get("text") or "").strip()
            if len(text) > MAX_EMBED_CHARS:
                c = dict(c)
                c["text"] = text[:MAX_EMBED_CHARS].rstrip() + "\n..."
            chunks.append(c)
    if not chunks:
        print("No chunks to embed.")
        return
    embedded = set()
    if FAB_CHECKPOINT.exists():
        try:
            data = json.loads(FAB_CHECKPOINT.read_text(encoding="utf-8"))
            embedded = set(data.get("embedded_chunk_ids", []))
        except Exception:
            pass
    try:
        import src.index.embed_chunks as ec
    except ImportError:
        import embed_chunks as ec
    orig_save = ec.save_checkpoint
    def save_fab(ids):
        CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
        FAB_CHECKPOINT.write_text(json.dumps({"embedded_chunk_ids": list(ids), "total_embedded": len(ids)}, indent=2), encoding="utf-8")
    ec.save_checkpoint = save_fab
    if not check_ollama_available():
        print("Ollama not available. Skip embed.")
        ec.save_checkpoint = orig_save
        return
    client = QdrantClient(url=QDRANT_URL, timeout=10)
    if not setup_qdrant_collection(client, QDRANT_COLLECTION_NAME, EMBEDDING_DIMENSION):
        ec.save_checkpoint = orig_save
        return
    try:
        stats = embed_and_upload_chunks(
            chunks, client, QDRANT_COLLECTION_NAME,
            embedded_chunk_ids=embedded,
            checkpoint_interval=1,
        )
    finally:
        ec.save_checkpoint = orig_save
    save_fab(embedded)
    print(f"Embedded: {stats['embedded']}, skipped: {stats['skipped']}, failed: {stats['failed']}")


def main():
    print("Step 1: Chunk fabrication sources...")
    n = run_chunk()
    if n == 0:
        return
    print("\nStep 2: Embed and upsert to Qdrant...")
    run_embed()


if __name__ == "__main__":
    main()
