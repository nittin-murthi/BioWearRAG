# Import standard libraries
import json
import os
import re
import sys
from hashlib import sha1
from pathlib import Path
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

import requests

try:
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams
    QDRANT_AVAILABLE = True
except ImportError:
    QDRANT_AVAILABLE = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

PDF_DIR = PROJECT_ROOT / "data" / "papers" / "pdfs"
PARSED_DIR = PROJECT_ROOT / "data" / "papers" / "parsed_tei"
CHUNKS_DIR = PROJECT_ROOT / "data" / "papers" / "chunks"
CHUNKS_JSONL = CHUNKS_DIR / "paper_corpus_chunks.jsonl"
CHECKPOINT_FILE = CHUNKS_DIR / ".embedding_checkpoint_papers.json"
UPSERT_BATCH_SIZE = 500  # Upsert and save checkpoint every N points to limit memory

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION = "biomedical_wearables_chunks"
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_EMBED_MODEL = "nomic-embed-text"
EMBEDDING_DIMENSION = 768

MAX_CHUNK_CHARS = 1200
CHUNK_OVERLAP_CHARS = 150

COLLECTION_KEYWORDS = {
    "materials_polymers": [
        "adhesion", "hydrogel", "elastomer", "encapsulation", "polymer",
        "silicone", "pdms", "polyurethane", "conductive", "ink", "substrate",
        "stretchable", "biocompatible material"
    ],
    "biocompatibility_skin": [
        "skin", "irritation", "iso", "biocompatibility", "cytotoxicity",
        "allergy", "contact", "dermatitis", "patch", "comfort"
    ],
    "fabrication_methods": [
        "printing", "casting", "laser", "microfluidics", "etching",
        "3d printing", "inkjet", "screen printing", "molding", "fabrication"
    ],
    "signal_processing_ml": [
        "kalman", "filter", "fusion", "cnn", "machine learning",
        "signal processing", "feature extraction", "classification"
    ],
    "power_wireless": [
        "ble", "bluetooth", "duty cycle", "battery", "nfc",
        "energy harvesting", "wireless", "power", "charging"
    ],
    "wearable_sensors": [
        "sensor", "imu", "ecg", "emg", "fsr", "ppg", "sweat", "biosensor",
        "accelerometer", "gyroscope", "heart rate", "motion"
    ],
}


def _infer_collection(title: str) -> str:
    title_lower = title.lower()
    best = ("wearable_sensors", 0)
    for collection, keywords in COLLECTION_KEYWORDS.items():
        score = sum(1 for kw in keywords if kw in title_lower)
        if score > best[1]:
            best = (collection, score)
    return best[0]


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
    url = f"{OLLAMA_BASE_URL}/api/embeddings"
    try:
        response = requests.post(url, json={"model": OLLAMA_EMBED_MODEL, "prompt": text}, timeout=60)
        if response.status_code != 200:
            return None
        data = response.json()
        return data.get("embedding")
    except Exception:
        return None


def _setup_collection(client: QdrantClient) -> None:
    collections = client.get_collections().collections
    if any(col.name == QDRANT_COLLECTION for col in collections):
        return
    client.create_collection(
        collection_name=QDRANT_COLLECTION,
        vectors_config=VectorParams(size=EMBEDDING_DIMENSION, distance=Distance.COSINE),
    )


def _load_checkpoint() -> set:
    if not CHECKPOINT_FILE.exists():
        return set()
    try:
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        ids = set(data.get("embedded_chunk_ids", []))
        print(f"Resuming: {len(ids)} paper chunks already embedded (checkpoint loaded)", flush=True)
        return ids
    except Exception as e:
        print(f"Could not load checkpoint: {e}. Starting from scratch.", flush=True)
        return set()


def _save_checkpoint(embedded_chunk_ids: set) -> None:
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {"embedded_chunk_ids": list(embedded_chunk_ids), "total_embedded": len(embedded_chunk_ids)},
            f,
            indent=2,
        )


def chunk_and_index() -> dict:
    if not PARSED_DIR.exists():
        raise FileNotFoundError(f"Parsed TEI directory not found: {PARSED_DIR}")

    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    tei_files = sorted(PARSED_DIR.glob("*.tei.xml"))
    n_papers = len(tei_files)
    print(f"Found {n_papers} papers in {PARSED_DIR}", flush=True)

    # Phase 1: Chunk and stream-write to JSONL (one paper at a time to limit memory)
    total_chunks = 0
    with open(CHUNKS_JSONL, "w", encoding="utf-8") as f:
        for paper_idx, tei_path in enumerate(tei_files):
            paper_id = tei_path.stem.replace(".tei", "")
            pdf_path = PDF_DIR / f"{paper_id}.pdf"
            title = paper_id.replace("_", " ").replace("-", " ").strip()
            collection = _infer_collection(title)
            for section in _iter_section_texts(tei_path):
                for idx, chunk_text in enumerate(_chunk_text(section["text"])):
                    chunk_id = sha1(f"{paper_id}:{section['section_path']}:{idx}".encode("utf-8")).hexdigest()
                    chunk = {
                        "chunk_id": chunk_id,
                        "text": chunk_text,
                        "paper_id": paper_id,
                        "title": title,
                        "year": None,
                        "section_path": section["section_path"],
                        "source_url": None,
                        "pdf_url": str(pdf_path) if pdf_path.exists() else None,
                        "collection": collection,
                    }
                    f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
                    total_chunks += 1
            if (paper_idx + 1) % 50 == 0 or paper_idx == 0:
                print(f"  Chunked {paper_idx + 1}/{n_papers} papers -> {total_chunks} chunks so far", flush=True)

    print(f"Chunking done: {total_chunks} total chunks written to {CHUNKS_JSONL}", flush=True)
    stats = {"chunks": total_chunks, "indexed": 0}

    if not QDRANT_AVAILABLE:
        return stats

    embedded_chunk_ids = _load_checkpoint()
    print("Connecting to Qdrant. Embedding in batches and upserting every {} points (checkpoint saved each batch)...".format(UPSERT_BATCH_SIZE), flush=True)
    client = QdrantClient(url=QDRANT_URL, timeout=30)
    _setup_collection(client)

    points = []
    batch_chunk_ids = []
    indexed_this_run = 0
    line_num = 0
    with open(CHUNKS_JSONL, "r", encoding="utf-8") as f:
        for line in f:
            line_num += 1
            chunk = json.loads(line)
            if chunk["chunk_id"] in embedded_chunk_ids:
                continue
            embedding = _get_embedding(chunk["text"])
            if embedding is None:
                continue
            payload = {
                "chunk_id": chunk["chunk_id"],
                "paper_id": chunk["paper_id"],
                "title": chunk["title"],
                "year": chunk["year"],
                "section_path": chunk["section_path"],
                "source_url": chunk["source_url"],
                "pdf_url": chunk["pdf_url"],
                "collection": chunk["collection"],
                "text": chunk["text"],
            }
            point_id = abs(hash(chunk["chunk_id"])) % (2**63 - 1)
            points.append(PointStruct(id=point_id, vector=embedding, payload=payload))
            batch_chunk_ids.append(chunk["chunk_id"])
            indexed_this_run += 1

            if len(points) >= UPSERT_BATCH_SIZE:
                client.upsert(collection_name=QDRANT_COLLECTION, points=points)
                embedded_chunk_ids.update(batch_chunk_ids)
                _save_checkpoint(embedded_chunk_ids)
                print(f"  Upserted batch of {len(points)} -> {len(embedded_chunk_ids)}/{total_chunks} chunks indexed (checkpoint saved)", flush=True)
                points = []
                batch_chunk_ids = []

    if points:
        client.upsert(collection_name=QDRANT_COLLECTION, points=points)
        embedded_chunk_ids.update(batch_chunk_ids)
        _save_checkpoint(embedded_chunk_ids)
        print(f"  Final upsert: {len(points)} points -> {len(embedded_chunk_ids)}/{total_chunks} total (checkpoint saved)", flush=True)

    stats["indexed"] = len(embedded_chunk_ids)
    print("Papers indexing complete. Total in Qdrant: {}.".format(stats["indexed"]), flush=True)
    return stats


if __name__ == "__main__":
    stats = chunk_and_index()
    print("\nPaper corpus chunking/indexing:\n")
    print(f"Chunks written: {stats['chunks']}")
    if QDRANT_AVAILABLE:
        print(f"Chunks indexed: {stats['indexed']}")
    else:
        print("Qdrant client not available; indexing skipped.")
