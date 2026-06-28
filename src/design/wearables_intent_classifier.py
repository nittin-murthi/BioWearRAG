"""
Wearables-scoped intent classifier for the wearable scaffold agent.

Classifies user messages into:
- wearables_scaffold: User wants to scaffold hardware/sensing/power onto a materials design.
- question:           User asks about hardware, sensing, power, signal processing, or the full design.
- out_of_scope:       User asks about materials-only topics (redirect to materials agent).
- other:              Greetings, thanks, off-topic.

Uses Ollama by default for fast/cheap classification.
"""

import json
import os
import re
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm, extract_json
from src.design.intent_classifier import (
    CLASSIFIER_LLM_PROVIDER,
    CHAT_LLM_PROVIDER,
    summarize_design,
)


_WEARABLES_CLASSIFIER_SYSTEM = """You are a routing classifier for a WEARABLES SCAFFOLD design assistant.
This assistant takes a materials-only design and adds the hardware, sensing, power, and signal processing layers to create a full wearable device design.

It handles: MCU selection, sensor selection, power budgeting, battery sizing, wireless protocol, signal processing pipeline, ADC selection, firmware requirements, and hardware integration into the materials fabrication plan.

It does NOT handle: changing substrate materials, electrode chemistry, encapsulation polymers, or fabrication processes for the materials layer (those belong to the Materials Agent).

Given the user's message and optional design context, classify the intent.

Output ONLY valid JSON with these keys:
- intent: one of "wearables_scaffold", "question", "out_of_scope", "other"
- design_prompt: If intent is "wearables_scaffold", write a clean, self-contained prompt describing the wearable device requirements (sensing modality, wear time, power constraints, etc.). If not, set to null.
- confidence: a float 0-1
- reasoning: one sentence explaining your classification.

Classification rules:
1. "wearables_scaffold" — the user wants to scaffold/build/generate the full wearable design from an existing materials design, add hardware components, or specify sensing/power requirements for their materials.
2. "question" — the user asks about hardware choices, sensor options, power budget, signal processing, the current design's hardware sections, or general wearable electronics knowledge.
3. "out_of_scope" — the user asks about changing materials, electrode chemistry, substrate polymers, fabrication processes, or biocompatibility. These belong to the Materials Agent.
4. "other" — greetings, thanks, off-topic, or ambiguous messages.

No markdown. Output only the JSON object."""


def classify_wearables_intent(
    user_message: str,
    design_summary: Optional[str] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    chat_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Classify a user message for the wearables scaffold agent."""
    provider = chat_provider or CLASSIFIER_LLM_PROVIDER

    context_parts = []
    if design_summary:
        context_parts.append(f"Current design summary:\n{design_summary}")
    if chat_history:
        recent = chat_history[-6:]
        history_lines = []
        for m in recent:
            role = m.get("role", "user")
            content = (m.get("content") or "").strip()
            if role == "user":
                history_lines.append(f"User: {content[:400]}")
            else:
                history_lines.append(f"Assistant: {content[:150]}")
        history_str = "\n".join(history_lines)
        context_parts.append(f"Recent conversation:\n{history_str}")

    context_block = "\n\n".join(context_parts) if context_parts else "No design loaded yet."

    user_prompt = (
        f"Context:\n{context_block}\n\n"
        f"User message: {user_message}\n\n"
        "Classify the intent. Output only JSON."
    )

    try:
        raw = call_llm(
            [
                {"role": "system", "content": _WEARABLES_CLASSIFIER_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            provider=provider,
        )
        result = extract_json(raw)
    except Exception:
        return {
            "intent": "question",
            "design_prompt": None,
            "confidence": 0.3,
            "reasoning": "Classification failed; defaulting to question.",
        }

    intent = str(result.get("intent", "question")).lower().strip()
    if intent not in ("wearables_scaffold", "question", "out_of_scope", "other"):
        intent = "question"

    design_prompt = result.get("design_prompt")
    if intent != "wearables_scaffold":
        design_prompt = None
    elif design_prompt is not None and not isinstance(design_prompt, str):
        design_prompt = json.dumps(design_prompt)

    confidence = 0.5
    try:
        confidence = float(result.get("confidence", 0.5))
    except (TypeError, ValueError):
        pass

    reasoning = str(result.get("reasoning", ""))

    return {
        "intent": intent,
        "design_prompt": design_prompt,
        "confidence": confidence,
        "reasoning": reasoning,
    }


def summarize_wearables(design: Dict[str, Any]) -> str:
    """Build a concise summary of a wearable design, emphasizing hardware/sensing/power."""
    return summarize_design(design)
