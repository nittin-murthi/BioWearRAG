# Import standard libraries
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from qdrant_client import QdrantClient
    QDRANT_AVAILABLE = True
except ImportError:
    QDRANT_AVAILABLE = False

try:
    from sentence_transformers import CrossEncoder
    RERANKER_AVAILABLE = True
except ImportError:
    RERANKER_AVAILABLE = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "biomedical_wearables_chunks")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_EMBED_MODEL = "nomic-embed-text"

TOP_K = 20
MOTION_MIN_CITATIONS = 2
RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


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


def _retrieve_chunks(query: str) -> List[dict]:
    """Retrieve chunks from Qdrant using query embedding. Returns [] if offline or Qdrant/Ollama unavailable."""
    if not QDRANT_AVAILABLE:
        return []

    try:
        client = QdrantClient(url=QDRANT_URL, timeout=30)
    except Exception:
        return []

    embedding = _get_embedding(query)
    if embedding is None:
        return []

    try:
        results = client.query_points(
            collection_name=QDRANT_COLLECTION,
            query=embedding,
            limit=TOP_K,
            with_payload=True,
            with_vectors=False,
        )
    except Exception:
        return []

    chunks = []
    for point in results.points:
        payload = point.payload or {}
        payload["score"] = point.score
        chunks.append(payload)

    if RERANKER_AVAILABLE and chunks:
        try:
            reranker = CrossEncoder(RERANKER_MODEL)
            pairs = [(query, chunk.get("text", "")) for chunk in chunks]
            scores = reranker.predict(pairs)
            for chunk, score in zip(chunks, scores):
                chunk["rerank_score"] = float(score)
            chunks.sort(key=lambda c: c.get("rerank_score", 0.0), reverse=True)
        except Exception:
            pass

    return chunks


def _citation_for_chunk(chunk: dict) -> dict:
    return {
        "paper_id": chunk.get("paper_id"),
        "section_path": chunk.get("section_path"),
        "pdf_url": chunk.get("pdf_url"),
        "source_url": chunk.get("source_url"),
    }


def _decision_summary(report: dict) -> dict:
    return {
        "overall_pass": report.get("overall_pass"),
        "power": report.get("power"),
        "bandwidth": report.get("bandwidth"),
        "voltage": report.get("voltage"),
    }


def explain_entity(report: dict) -> dict:
    entity = report.get("entity")
    query = (
        f"{entity} ECG electrode motion artifacts dry textile electrodes "
        "contact impedance skin-electrode interface motion noise mitigation"
    )

    chunks = _retrieve_chunks(query)

    literature_support = []
    citations = []
    for chunk in chunks:
        snippet = chunk.get("text", "")
        if not snippet:
            continue
        citation = _citation_for_chunk(chunk)
        literature_support.append(
            {
                "text": snippet[:400],
                "citations": [citation],
            }
        )
        citations.append(citation)

    motion_artifacts = []
    for chunk in chunks:
        text = (chunk.get("text") or "").lower()
        if "motion" in text and ("artifact" in text or "artefact" in text or "noise" in text):
            citation = _citation_for_chunk(chunk)
            motion_artifacts.append(
                {
                    "text": (chunk.get("text") or "")[:400],
                    "citations": [citation],
                }
            )
        if len(motion_artifacts) >= MOTION_MIN_CITATIONS:
            break

    return {
        "entity": entity,
        "note": "Explanation does not affect pass/fail.",
        "decision_summary": _decision_summary(report),
        "literature_support": literature_support,
        "motion_artifacts": motion_artifacts,
        "citations": citations,
    }


def load_constraint_report(path: Path) -> List[dict]:
    with open(path, "r") as f:
        return json.load(f)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RAG explanation generator (non-authoritative)")
    parser.add_argument("--entity", type=str, default=None, help="Entity name to explain")
    parser.add_argument(
        "--report",
        type=str,
        default=str(PROJECT_ROOT / "data" / "facts" / "ecg_constraint_report.json"),
    )
    parser.add_argument(
        "--output",
        type=str,
        default=str(PROJECT_ROOT / "data" / "eval" / "rag_explanations.json"),
    )
    parser.add_argument(
        "--collection",
        type=str,
        default=QDRANT_COLLECTION,
        help="Qdrant collection name",
    )

    args = parser.parse_args()

    reports = load_constraint_report(Path(args.report))
    if args.entity:
        reports = [r for r in reports if r.get("entity") == args.entity]

    global QDRANT_COLLECTION
    QDRANT_COLLECTION = args.collection

    explanations = [explain_entity(report) for report in reports]

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(explanations, f, indent=2)

    print("\nRAG explanations written:\n")
    print(output_path)
