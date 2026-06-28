"""
Materials-scoped RAG Q&A answerer for the materials design agent.

Answers questions ONLY about materials, electrodes, substrates,
biocompatibility, fabrication processes, and related material science topics.
Strips hardware/power/sensing context from the design before building prompts.
"""

import json
import os
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm
from src.design.materials_intent_classifier import summarize_materials, CHAT_LLM_PROVIDER


_MATERIALS_QA_SYSTEM = """You are a knowledgeable materials science assistant specializing in wearable device materials. Answer the user's question using:
1. The current design's materials and fabrication context (provided below).
2. The retrieved knowledge base excerpts (provided below).
3. Your general materials science expertise.

SCOPE RESTRICTION — You ONLY answer questions about:
- Electrode materials (PEDOT:PSS, Ag/AgCl, carbon, conductive polymers, AgNW, etc.)
- Substrates (polyimide, PDMS, polyurethane, textile, TPU, etc.)
- Encapsulation materials (parylene-C, PDMS, silicone, etc.)
- Skin contact layers and biocompatibility
- Fabrication processes (drop-casting, screen printing, sputtering, spin-coating, curing, etc.)
- Material properties (impedance, flexibility, stretchability, thickness, conductivity)

If the user asks about hardware, circuits, MCU selection, power management, wireless, sensing components, signal processing, or firmware, respond with:
"This question is about [topic], which is outside my materials-focused scope. Please toggle to the **Full Wearables Agent** for help with this."

RULES:
- Cite sources inline using [Source: <source_id>] when referencing specific facts.
- If a fact comes from the current design, say "per the current design" or similar.
- Be concise but thorough with materials-specific depth.
- Do NOT suggest hardware or circuit changes.
"""


def _retrieve_for_question(
    question: str,
    top_k: int = 10,
) -> List[Dict[str, Any]]:
    """Retrieve relevant chunks from Qdrant for the question."""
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


def _extract_materials_context(design: Dict[str, Any]) -> str:
    """Extract only materials-relevant context from a design JSON."""
    if not design:
        return ""

    parts = []
    summary = summarize_materials(design)
    parts.append(f"Current design summary: {summary}")

    # Only include materials and fabrication sections (NOT hardware/power/sensing)
    materials_only = {}
    for key in ("application", "materials", "fabrication"):
        if key in design:
            materials_only[key] = design[key]

    if materials_only:
        parts.append(f"Materials design details:\n{json.dumps(materials_only, indent=2)[:6000]}")

    # Include citations related to materials
    if design.get("citations"):
        cite_str = "\n".join(
            f"- [{c.get('source_id', '?')}] {c.get('quote', '')[:200]}"
            for c in design["citations"][:10]
        )
        parts.append(f"Design citations:\n{cite_str}")

    return "\n\n".join(parts)


def answer_materials_question(
    question: str,
    design: Optional[Dict[str, Any]] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    max_history_turns: int = 10,
    chat_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Answer a materials-scoped question using RAG.

    Args:
        question: The user's question.
        design: The current design JSON (if any).
        chat_history: Recent chat history.
        max_history_turns: Maximum chat history turns to include.
        chat_provider: LLM provider override.

    Returns:
        {"answer": str, "citations": [...]}
    """
    # 1. Retrieve from knowledge base
    chunks = _retrieve_for_question(question)
    kb_context = _build_context_from_chunks(chunks)
    citations = _format_citations(chunks)

    # 2. Build materials-only design context
    design_context = _extract_materials_context(design) if design else ""

    # 3. Build messages
    messages = [{"role": "system", "content": _MATERIALS_QA_SYSTEM}]

    if chat_history:
        recent = chat_history[-(max_history_turns * 2):]
        for msg in recent:
            messages.append({
                "role": msg["role"],
                "content": msg["content"][:500],
            })

    user_content_parts = []
    if design_context:
        user_content_parts.append(f"CURRENT DESIGN (materials only):\n{design_context}")
    if kb_context:
        user_content_parts.append(f"KNOWLEDGE BASE EXCERPTS:\n{kb_context}")
    user_content_parts.append(f"QUESTION: {question}")

    messages.append({
        "role": "user",
        "content": "\n\n".join(user_content_parts),
    })

    # 4. Call LLM
    provider = chat_provider or CHAT_LLM_PROVIDER
    try:
        answer = call_llm(messages, provider=provider)
    except Exception as e:
        answer = f"I encountered an error generating the answer: {e}"

    return {
        "answer": answer,
        "citations": citations,
    }
