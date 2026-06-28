"""
Wearables-scoped RAG Q&A answerer for the wearable scaffold agent.

Answers questions about hardware, sensing, power, signal processing, and
overall wearable device design.  Redirects pure materials questions to the
Materials Agent.
"""

import json
import os
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm
from src.design.intent_classifier import summarize_design, CHAT_LLM_PROVIDER


_WEARABLES_QA_SYSTEM = """You are a knowledgeable wearable-device design assistant specializing in hardware, sensing, signal processing, and power systems. Answer the user's question using:
1. The current design context (provided below).
2. The retrieved knowledge base excerpts (provided below).
3. Your general wearable electronics expertise.

SCOPE — You answer questions about:
- MCU/SoC selection and configuration
- Sensor components (AFE, IMU, optical, biopotential)
- Power budgeting, battery sizing, and duty cycling
- Wireless protocols (BLE, WiFi, LoRa, etc.)
- Signal processing pipelines (filtering, feature extraction)
- ADC resolution, sampling rates, and data acquisition
- Hardware integration with materials and fabrication

If the user asks about changing substrate materials, electrode chemistry, encapsulation polymers, or fabrication processes, respond with:
"This question is about materials science, which is handled by the **Materials Agent**. Please switch to the Materials Agent for this topic."

RULES:
- Cite sources inline using [Source: <source_id>] when referencing specific facts.
- If a fact comes from the current design, say "per the current design" or similar.
- Be concise but thorough with hardware-specific depth.
"""


def _retrieve_for_question(
    question: str,
    top_k: int = 10,
) -> List[Dict[str, Any]]:
    """Retrieve relevant chunks from Qdrant."""
    try:
        from src.retrieve.retrieval_pipeline import RetrievalPipeline
        pipeline = RetrievalPipeline()
        chunks = pipeline.retrieve(question, rerank_top_k=top_k)
        return chunks
    except Exception:
        return []


def _format_citations(chunks: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Extract citation metadata from retrieved chunks."""
    citations = []
    seen = set()
    for chunk in chunks:
        source_id = chunk.get("source_id") or chunk.get("paper_id") or ""
        chunk_id = chunk.get("chunk_id") or ""
        key = f"{source_id}:{chunk_id}"
        if key in seen or not source_id:
            continue
        seen.add(key)
        citations.append({
            "source_id": source_id,
            "chunk_id": chunk_id,
            "title": chunk.get("title") or chunk.get("section_path") or "",
            "quote": (chunk.get("text") or "")[:300],
        })
    return citations


def _build_context_from_chunks(chunks: List[Dict[str, Any]], max_chars: int = 8000) -> str:
    """Format retrieved chunks into a context string."""
    parts = []
    total = 0
    for i, chunk in enumerate(chunks):
        source_id = chunk.get("source_id") or chunk.get("paper_id") or f"source_{i}"
        text = (chunk.get("text") or "").strip()
        if not text:
            continue
        entry = f"[Source: {source_id}]\n{text}\n"
        if total + len(entry) > max_chars:
            break
        parts.append(entry)
        total += len(entry)
    return "\n".join(parts)


def answer_wearables_question(
    question: str,
    design: Optional[Dict[str, Any]] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    max_history_turns: int = 10,
    chat_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Answer a wearables-scoped question using RAG.

    Returns:
        {"answer": str, "citations": [...]}
    """
    chunks = _retrieve_for_question(question)
    kb_context = _build_context_from_chunks(chunks)
    citations = _format_citations(chunks)

    design_context = ""
    if design:
        design_summary = summarize_design(design)
        design_json_str = json.dumps(design, indent=2)[:6000]
        design_context = (
            f"Current design summary: {design_summary}\n\n"
            f"Full design details:\n{design_json_str}"
        )
        if design.get("citations"):
            cite_str = "\n".join(
                f"- [{c.get('source_id', '?')}] {c.get('quote', '')[:200]}"
                for c in design["citations"][:10]
            )
            design_context += f"\n\nDesign citations:\n{cite_str}"

    messages = [{"role": "system", "content": _WEARABLES_QA_SYSTEM}]

    if chat_history:
        recent = chat_history[-(max_history_turns * 2):]
        for msg in recent:
            messages.append({
                "role": msg["role"],
                "content": msg["content"][:500],
            })

    user_content_parts = []
    if design_context:
        user_content_parts.append(f"CURRENT DESIGN:\n{design_context}")
    if kb_context:
        user_content_parts.append(f"KNOWLEDGE BASE EXCERPTS:\n{kb_context}")
    user_content_parts.append(f"QUESTION: {question}")

    messages.append({
        "role": "user",
        "content": "\n\n".join(user_content_parts),
    })

    provider = chat_provider or CHAT_LLM_PROVIDER
    try:
        answer = call_llm(messages, provider=provider)
    except Exception as e:
        answer = f"I encountered an error generating the answer: {e}"

    return {
        "answer": answer,
        "citations": citations,
    }
