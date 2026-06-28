"""
Build LLM context from retrieved datasheet (and optional paper) chunks for system design.

Retrieves by query, formats chunks with source labels for citations, and returns
context string + citation list compatible with wearable_design.schema.json (source_id, chunk_id, quote).

For manufacturing/fabrication expertise: use include_papers=True with
include_fabrication_and_materials=True (default), or use build_full_design_context()
which retrieves from datasheets plus materials_polymers, biocompatibility_skin,
and fabrication_methods. Materials/fabrication content comes from the paper corpus
in Qdrant; ensure those collections are populated (e.g. chunk_papers + embed_chunks
with papers that have fabrication/materials content).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

try:
    from retrieval_pipeline import RetrievalPipeline, QDRANT_COLLECTION_NAME
except ImportError:
    from src.retrieve.retrieval_pipeline import RetrievalPipeline, QDRANT_COLLECTION_NAME


# Default: datasheets only so design context is component-authoritative
DEFAULT_COLLECTIONS = ["datasheets"]

# Paper collections for full design expert (materials, fabrication, biocompatibility, power, sensors, signal)
PAPER_COLLECTIONS_FULL = [
    "materials_polymers",
    "biocompatibility_skin",
    "fabrication_methods",
    "power_wireless",
    "wearable_sensors",
    "signal_processing_ml",
]


def build_design_context(
    query: str,
    collections: Optional[List[str]] = None,
    top_k: int = 10,
    include_papers: bool = False,
    include_fabrication_and_materials: bool = True,
) -> Dict:
    """
    Retrieve chunks and format for LLM system-design context.

    Args:
        query: Design-focused query (e.g. "ECG front-end ADC low noise", "low power PMIC").
        collections: Qdrant payload 'collection' filter. Default ["datasheets"].
        top_k: Number of chunks to return after rerank.
        include_papers: If True, add paper collections (power, sensors, signal; and if
            include_fabrication_and_materials, also materials, fabrication, biocompatibility).
        include_fabrication_and_materials: If True and include_papers, add
            materials_polymers, biocompatibility_skin, fabrication_methods so the LLM
            has manufacturing and materials expertise. Default True.

    Returns:
        {
            "context": str,   # Formatted for LLM (each chunk has [Source: ...] header)
            "citations": [{"source_id", "chunk_id", "quote"}, ...],  # For schema
            "chunks": [dict, ...],  # Raw chunk payloads
        }
    """
    if collections is None:
        collections = list(DEFAULT_COLLECTIONS)
    if include_papers:
        collections = list(collections) + [
            "power_wireless",
            "wearable_sensors",
            "signal_processing_ml",
        ]
        if include_fabrication_and_materials:
            collections.extend([
                "materials_polymers",
                "biocompatibility_skin",
                "fabrication_methods",
            ])

    pipeline = RetrievalPipeline()
    chunks = pipeline.retrieve(
        query,
        collections=collections,
        rerank_top_k=top_k,
    )
    return _format_context_and_citations(chunks)


def get_datasheet_context_for_design(
    sensing_query: Optional[str] = None,
    power_query: Optional[str] = None,
    hardware_query: Optional[str] = None,
    top_k_per_query: int = 5,
) -> Dict:
    """
    Build design context from multiple queries (sensing, power, hardware).
    Useful to inject into an LLM prompt for wearable system design.
    """
    collections = ["datasheets"]
    pipeline = RetrievalPipeline()
    all_chunks = []
    seen_ids = set()

    for label, q in [("sensing", sensing_query), ("power", power_query), ("hardware", hardware_query)]:
        if not q:
            continue
        chunks = pipeline.retrieve(q, collections=collections, rerank_top_k=top_k_per_query)
        for c in chunks:
            cid = c.get("chunk_id")
            if cid and cid not in seen_ids:
                seen_ids.add(cid)
                all_chunks.append(c)

    return _format_context_and_citations(all_chunks)


def build_full_design_context(
    task_spec_or_query: str,
    top_k_datasheets: int = 10,
    top_k_materials: int = 8,
    top_k_fabrication: int = 8,
    top_k_other_papers: int = 5,
) -> Dict:
    """
    Build design context so the LLM is a complete expert: components (datasheets)
    plus manufacturing and materials (papers). Use this when the device must
    satisfy a task spec and you want fabrication + materials awareness.

    Runs multiple retrievals:
      - Datasheets: components for sensing, power, hardware (from task/query).
      - Papers: materials & biocompatibility, fabrication/manufacturing,
        and optionally power/sensors/signal.

    Returns combined context string and citations for the design schema.
    """
    pipeline = RetrievalPipeline()
    seen_ids = set()
    all_chunks = []

    # 1) Datasheets: component-level (ECG/EEG, power, ADC, etc.)
    ds_chunks = pipeline.retrieve(
        task_spec_or_query,
        collections=["datasheets"],
        rerank_top_k=top_k_datasheets,
    )
    for c in ds_chunks:
        cid = c.get("chunk_id")
        if cid and cid not in seen_ids:
            seen_ids.add(cid)
            all_chunks.append(c)

    # 2) Materials & biocompatibility (for skin_contact_layer, substrate, encapsulation choices)
    for q, colls, k in [
        ("wearable EEG ECG materials biocompatibility skin contact substrate encapsulation", ["materials_polymers", "biocompatibility_skin"], top_k_materials),
        ("fabrication manufacturing process printing molding encapsulation wearable device", ["fabrication_methods"], top_k_fabrication),
        (task_spec_or_query, ["power_wireless", "wearable_sensors", "signal_processing_ml"], top_k_other_papers),
    ]:
        try:
            chunks = pipeline.retrieve(q, collections=colls, rerank_top_k=k)
            for c in chunks:
                cid = c.get("chunk_id")
                if cid and cid not in seen_ids:
                    seen_ids.add(cid)
                    all_chunks.append(c)
        except Exception:
            continue

    return _format_context_and_citations(all_chunks)


def _extract_parts_from_design(component_design: Dict[str, Any]) -> List[Tuple[str, str]]:
    """
    Extract part identifiers and role from a component design for question-driven retrieval.
    Returns list of (part_number, role) e.g. [("ADS1293", "AFE"), ("CC2652P", "MCU")].
    """
    parts = []
    signals = (component_design.get("sensing") or {}).get("signals") or []
    for sig in signals:
        if not isinstance(sig, dict):
            continue
        p = (sig.get("sensor_part") or "").strip()
        if p:
            parts.append((p, "AFE/sensor"))
    mcu = (component_design.get("hardware") or {}).get("mcu") or ""
    if mcu.strip():
        parts.append((mcu.strip(), "MCU"))
    return parts


def _part_queries_for_retrieval(parts: List[Tuple[str, str]], use_case: str) -> List[str]:
    """
    Build concrete design questions for each part so retrieval is evidence-seeking, not topic-based.
    """
    queries = []
    for part, role in parts:
        if "AFE" in role or "sensor" in role:
            queries.append(f"{part} current consumption typical operating {use_case}")
            queries.append(f"{part} power supply electrical characteristics")
        else:
            queries.append(f"{part} average current power consumption BLE")
            queries.append(f"{part} active sleep current typical")
    return queries


def retrieve_question_driven(
    part_queries: List[str],
    collections: Optional[List[str]] = None,
    top_k_per_query: int = 5,
) -> Dict:
    """
    Run retrieval for each design question (e.g. "ADS1293 current consumption ECG mode").
    Returns combined context and citations so numbers can be grounded in part-specific evidence.
    """
    if not part_queries:
        return {"context": "", "citations": [], "chunks": []}
    if collections is None:
        collections = ["datasheets"]
    pipeline = RetrievalPipeline()
    seen_ids = set()
    all_chunks = []
    for q in part_queries:
        try:
            chunks = pipeline.retrieve(q, collections=collections, rerank_top_k=top_k_per_query)
            for c in chunks:
                cid = c.get("chunk_id")
                if cid and cid not in seen_ids:
                    seen_ids.add(cid)
                    all_chunks.append(c)
        except Exception:
            continue
    return _format_context_and_citations(all_chunks)


def build_context_for_proposed_parts(
    component_design: Dict[str, Any],
    use_case: str,
    top_k_per_query: int = 5,
) -> Dict:
    """
    Question-driven RAG: given proposed parts (sensor_part, mcu), retrieve evidence for
    current/power so power_breakdown and runtime can be derived from datasheets.
    """
    parts = _extract_parts_from_design(component_design)
    if not parts:
        return {"context": "", "citations": [], "chunks": []}
    queries = _part_queries_for_retrieval(parts, use_case)
    return retrieve_question_driven(
        queries,
        collections=["datasheets"],
        top_k_per_query=top_k_per_query,
    )


def _format_context_and_citations(chunks: List[Dict]) -> Dict:
    """Build context string and citation list from chunk list."""
    context_parts = []
    citations = []
    for c in chunks:
        source_id = c.get("paper_id") or c.get("source_id") or "unknown"
        section = c.get("section_path") or ""
        chunk_id = c.get("chunk_id") or ""
        text = (c.get("text") or "").strip()
        if not text:
            continue
        quote = text[:200] + "..." if len(text) > 200 else text
        context_parts.append(f"[Source: {source_id}, {section}]\n{text}")
        citations.append({"source_id": source_id, "chunk_id": chunk_id, "quote": quote})
    return {
        "context": "\n\n---\n\n".join(context_parts),
        "citations": citations,
        "chunks": chunks,
    }


if __name__ == "__main__":
    import sys
    q = sys.argv[1] if len(sys.argv) > 1 else "ECG front-end ADC low noise"
    out = build_design_context(q, top_k=5)
    print("Context length:", len(out["context"]))
    print("Citations:", len(out["citations"]))
    print("\n--- Context preview ---\n")
    print(out["context"][:2000] + ("..." if len(out["context"]) > 2000 else ""))
