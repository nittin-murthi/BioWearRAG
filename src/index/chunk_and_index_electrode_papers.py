# Import standard libraries
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.request
from hashlib import sha1
from pathlib import Path
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

try:
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams
    QDRANT_AVAILABLE = True
except ImportError:
    QDRANT_AVAILABLE = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

MANIFEST_PATH = PROJECT_ROOT / "data" / "papers_electrodes" / "manifest.csv"
PARSED_DIR = PROJECT_ROOT / "data" / "papers_electrodes" / "parsed_tei"
CHUNKS_DIR = PROJECT_ROOT / "data" / "papers_electrodes" / "chunks"
CHUNKS_JSONL = CHUNKS_DIR / "electrode_paper_chunks.jsonl"

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION = "electrode_papers_chunks"
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_EMBED_MODEL = "nomic-embed-text"
EMBEDDING_DIMENSION = 768

MAX_CHUNK_CHARS = 1200
CHUNK_OVERLAP_CHARS = 150


def _load_manifest(path: Path) -> Dict[str, dict]:
    manifest = {}
    with open(path, "r", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            manifest[row["paper_id"].strip()] = row
    return manifest


def _normalize_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _chunk_text(text: str) -> List[str]:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks = []
    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        if len(current) + len(sentence) + 1 > MAX_CHUNK_CHARS:
            if current:
                chunks.append(current.strip())
                current = current[-CHUNK_OVERLAP_CHARS:] if CHUNK_OVERLAP_CHARS > 0 else ""
        current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current.strip())
    return chunks


def _iter_section_texts(tei_path: Path) -> List[dict]:
    tree = ET.parse(tei_path)
    root = tree.getroot()
    ns = {"tei": "http://www.tei-c.org/ns/1.0"}

    sections = []
    for div in root.findall(".//tei:text//tei:div", ns):
        heads = [h.text.strip() for h in div.findall("./tei:head", ns) if h.text]
        section_title = " > ".join(heads) if heads else "Body"
        paragraphs = []
        for p in div.findall(".//tei:p", ns):
            if p.text:
                paragraphs.append(p.text)
        section_text = _normalize_text(" ".join(paragraphs))
        if section_text:
            sections.append(
                {
                    "section_path": section_title,
                    "text": section_text,
                }
            )
    return sections


def _get_embedding(text: str) -> Optional[List[float]]:
    """Get embedding via Ollama using stdlib urllib (no requests dependency). Returns None if offline/unavailable."""
    url = f"{OLLAMA_BASE_URL}/api/embeddings"
    try:
        data = json.dumps({"model": OLLAMA_EMBED_MODEL, "prompt": text}).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as response:
            if response.status != 200:
                return None
            body = response.read().decode("utf-8")
            result = json.loads(body)
            return result.get("embedding")
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, ValueError, json.JSONDecodeError):
        return None


def _setup_collection(client: QdrantClient) -> None:
    collections = client.get_collections().collections
    if any(col.name == QDRANT_COLLECTION for col in collections):
        return
    client.create_collection(
        collection_name=QDRANT_COLLECTION,
        vectors_config=VectorParams(size=EMBEDDING_DIMENSION, distance=Distance.COSINE),
    )


def chunk_and_index() -> dict:
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Manifest not found: {MANIFEST_PATH}")

    manifest = _load_manifest(MANIFEST_PATH)
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)

    chunks = []
    for paper_id, meta in manifest.items():
        tei_path = PARSED_DIR / f"{paper_id}.tei.xml"
        if not tei_path.exists():
            continue
        for section in _iter_section_texts(tei_path):
            for idx, chunk_text in enumerate(_chunk_text(section["text"])):
                chunk_id = sha1(f"{paper_id}:{section['section_path']}:{idx}".encode("utf-8")).hexdigest()
                chunks.append(
                    {
                        "chunk_id": chunk_id,
                        "text": chunk_text,
                        "paper_id": paper_id,
                        "title": meta["title"],
                        "year": int(meta["year"]),
                        "section_path": section["section_path"],
                        "source_url": meta["source_url"],
                        "pdf_url": meta["pdf_url"],
                    }
                )

    with open(CHUNKS_JSONL, "w") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk) + "\n")

    stats = {"chunks": len(chunks), "indexed": 0}

    if not QDRANT_AVAILABLE:
        stats["indexed"] = 0
        return stats

    client = QdrantClient(url=QDRANT_URL, timeout=30)
    _setup_collection(client)

    points = []
    for chunk in chunks:
        embedding = _get_embedding(chunk["text"])
        if embedding is None:
            continue
        payload = {
            "paper_id": chunk["paper_id"],
            "title": chunk["title"],
            "year": chunk["year"],
            "section_path": chunk["section_path"],
            "source_url": chunk["source_url"],
            "pdf_url": chunk["pdf_url"],
            "text": chunk["text"],
        }
        points.append(PointStruct(id=chunk["chunk_id"], vector=embedding, payload=payload))

    if points:
        client.upsert(collection_name=QDRANT_COLLECTION, points=points)
        stats["indexed"] = len(points)

    return stats


if __name__ == "__main__":
    stats = chunk_and_index()
    print("\nElectrode paper chunking/indexing:\n")
    print(f"Chunks written: {stats['chunks']}")
    if QDRANT_AVAILABLE:
        print(f"Chunks indexed: {stats['indexed']}")
    else:
        print("Qdrant client not available; indexing skipped.")
