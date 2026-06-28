"""
Embed datasheet chunks (from datasheets_all_chunks.jsonl) into Qdrant.

Uses same collection as papers (biomedical_wearables_chunks) with payload
collection="datasheets" so retrieval can include or filter by datasheets.
Checkpoint: .embedding_checkpoint_datasheets.json for resume. Progress is
saved after every batch (checkpoint_interval=1) so if Ollama crashes you can
re-run and continue from the last uploaded batch.
"""

import json
import logging
import os
import sys
from pathlib import Path
from typing import List, Optional, Set

try:
    from embed_chunks import (
        check_ollama_available,
        setup_qdrant_collection,
        embed_and_upload_chunks,
        QDRANT_URL,
        QDRANT_COLLECTION_NAME,
        EMBEDDING_DIMENSION,
    )
except ImportError:
    from src.index.embed_chunks import (
        check_ollama_available,
        setup_qdrant_collection,
        embed_and_upload_chunks,
        QDRANT_URL,
        QDRANT_COLLECTION_NAME,
        EMBEDDING_DIMENSION,
    )

BASE_DIR = Path(__file__).resolve().parents[2]
CHUNKS_DIR = BASE_DIR / "data" / "chunks"
DATASHEETS_JSONL = CHUNKS_DIR / "datasheets_all_chunks.jsonl"
CHECKPOINT_FILE = CHUNKS_DIR / ".embedding_checkpoint_datasheets.json"

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def load_checkpoint_datasheets() -> Set[str]:
    if not CHECKPOINT_FILE.exists():
        return set()
    try:
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get("embedded_chunk_ids", []))
    except Exception as e:
        logger.warning(f"Checkpoint load failed: {e}")
        return set()


def save_checkpoint_datasheets(embedded_chunk_ids: Set[str]):
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "embedded_chunk_ids": list(embedded_chunk_ids),
            "total_embedded": len(embedded_chunk_ids),
        }, f, indent=2)


# Ollama nomic-embed-text context limit varies by version; truncate to avoid 500 errors
# 2048 chars keeps us under ~512–1024 tokens for dense datasheet text/tables
MAX_EMBED_CHARS = 2048


def load_datasheet_chunks(limit: Optional[int] = None) -> List[dict]:
    if not DATASHEETS_JSONL.exists():
        logger.error(f"Not found: {DATASHEETS_JSONL}. Run chunk_datasheets.py first.")
        return []
    chunks = []
    with open(DATASHEETS_JSONL, "r", encoding="utf-8") as f:
        for i, line in enumerate(f):
            if limit and i >= limit:
                break
            c = json.loads(line)
            text = (c.get("text") or "").strip()
            if len(text) > MAX_EMBED_CHARS:
                c = dict(c)
                c["text"] = text[:MAX_EMBED_CHARS].rstrip() + "\n..."
            chunks.append(c)
    logger.info(f"Loaded {len(chunks)} datasheet chunks")
    return chunks


def main():
    limit = os.environ.get("DATASHEET_EMBED_LIMIT")
    limit_n = int(limit) if limit else None
    if limit_n:
        logger.info(f"Embedding up to {limit_n} datasheet chunks (DATASHEET_EMBED_LIMIT)")
    logger.info("Embedding datasheet chunks -> Qdrant (same collection, collection=datasheets)")
    if not check_ollama_available():
        sys.exit(1)
    try:
        from qdrant_client import QdrantClient
    except ImportError:
        logger.error("pip install qdrant-client")
        sys.exit(1)
    client = QdrantClient(url=QDRANT_URL, timeout=10)
    if not setup_qdrant_collection(client, QDRANT_COLLECTION_NAME, EMBEDDING_DIMENSION):
        sys.exit(1)
    chunks = load_datasheet_chunks(limit=limit_n)
    if not chunks:
        sys.exit(1)
    embedded = load_checkpoint_datasheets()
    try:
        import embed_chunks as ec
    except ImportError:
        import src.index.embed_chunks as ec
    orig_save = ec.save_checkpoint
    ec.save_checkpoint = save_checkpoint_datasheets
    try:
        stats = embed_and_upload_chunks(
            chunks,
            client,
            QDRANT_COLLECTION_NAME,
            embedded_chunk_ids=embedded,
            checkpoint_interval=1,  # save after every batch so Ollama crashes don't lose progress
        )
    finally:
        ec.save_checkpoint = orig_save
    save_checkpoint_datasheets(embedded)
    logger.info(f"Embedded: {stats['embedded']}, skipped: {stats['skipped']}, failed: {stats['failed']}")


if __name__ == "__main__":
    main()
