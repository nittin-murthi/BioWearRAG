"""
Intent classifier for the design chat agent.

Classifies user messages into:
- new_design: User wants a new or modified design (extracts design prompt).
- question:   User is asking about the current design or domain knowledge.
- other:      Greetings, thanks, off-topic.

Uses Ollama by default for fast/cheap classification (override with chat_provider).
"""

import json
import os
import re
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm, extract_json

# Provider for intent classification — cheap/fast task, use local model
CLASSIFIER_LLM_PROVIDER = os.getenv("CLASSIFIER_LLM_PROVIDER", "ollama").strip().lower()

# Provider for Q&A and conversational responses — needs high quality
CHAT_LLM_PROVIDER = os.getenv("CHAT_LLM_PROVIDER", "claude").strip().lower()

_CLASSIFIER_SYSTEM = """You are a routing classifier for a wearable-device design assistant.

Given the user's message and a summary of the current design, classify the intent.

Output ONLY valid JSON with these keys:
- intent: one of "new_design", "question", "other"
- design_prompt: If intent is "new_design", write a clean, self-contained design prompt that can be fed to a design pipeline. Include all relevant constraints and requirements from the user's message AND the existing design context (carry forward anything the user didn't explicitly change). CRITICAL: If the user asks to REMOVE, EXCLUDE, or NOT USE a specific material/component, the design_prompt MUST include that exclusion as an explicit constraint (e.g. "Do not use PEDOT:PSS") and MUST NOT re-include the excluded item as a requirement. Exclusions take priority over carry-forward. If intent is not "new_design", set to null.
- confidence: a float 0-1 indicating how confident you are in the classification.
- reasoning: one sentence explaining your classification.

Classification rules:
1. "new_design" — the user is requesting a NEW device design, a MODIFICATION of the current design, or wants to regenerate with different parameters/materials/constraints. Even subtle requests like "what if we used X instead of Y" or "can you try without Z" count as new_design.
2. "question" — the user is asking about the current design, why a decision was made, technical details, material properties, fabrication steps, or general domain knowledge. They are NOT asking for a change or new design.
3. "other" — greetings, thanks, off-topic, or ambiguous messages that don't fit the above.

No markdown. Output only the JSON object."""


def classify_intent(
    user_message: str,
    design_summary: Optional[str] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    chat_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Classify a user message into an intent.

    Args:
        user_message: The user's chat message.
        design_summary: Optional one-paragraph summary of the current design.
        chat_history: Optional recent chat history (list of {"role", "content"}).
        chat_provider: LLM provider for classification ('ollama'|'claude').
                       Defaults to CLASSIFIER_LLM_PROVIDER ('ollama').

    Returns:
        {
            "intent": "new_design" | "question" | "other",
            "design_prompt": str | None,
            "confidence": float,
            "reasoning": str,
        }
    """
    provider = chat_provider or CLASSIFIER_LLM_PROVIDER

    context_parts = []
    if design_summary:
        context_parts.append(f"Current design summary:\n{design_summary}")
    if chat_history:
        recent = chat_history[-6:]  # Last 3 exchanges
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
                {"role": "system", "content": _CLASSIFIER_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            provider=provider,
        )
        result = extract_json(raw)
    except Exception:
        # Fallback: treat as question if we can't classify
        return {
            "intent": "question",
            "design_prompt": None,
            "confidence": 0.3,
            "reasoning": "Classification failed; defaulting to question.",
        }

    # Normalize
    intent = str(result.get("intent", "question")).lower().strip()
    if intent not in ("new_design", "question", "other"):
        intent = "question"

    design_prompt = result.get("design_prompt")
    if intent != "new_design":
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


def summarize_design(design: Dict[str, Any]) -> str:
    """Build a concise text summary of a design JSON for the classifier and QA context."""
    parts = []
    app = design.get("application", {})
    if app:
        parts.append(
            f"Application: {app.get('use_case', 'N/A')}, "
            f"worn on {app.get('wear_location', 'N/A')}, "
            f"target {app.get('target_wear_time_hours', '?')}h wear time."
        )

    sensing = design.get("sensing", {})
    if sensing.get("signals"):
        sigs = ", ".join(
            f"{s.get('signal_type', '?')} via {s.get('sensor_part', s.get('sensor_type', '?'))}"
            for s in sensing["signals"]
        )
        parts.append(f"Sensing: {sigs} at {sensing.get('sampling_rate_hz', '?')} Hz.")

    hw = design.get("hardware", {})
    if hw:
        parts.append(f"Hardware: MCU={hw.get('mcu', '?')}, wireless={hw.get('wireless', '?')}.")

    power = design.get("power", {})
    if power:
        parts.append(
            f"Power: {power.get('battery_capacity_mAh', '?')} mAh battery, "
            f"{power.get('estimated_average_current_mA', '?')} mA avg, "
            f"{power.get('estimated_runtime_hours', '?')}h runtime."
        )

    materials = design.get("materials", {})
    if materials:
        parts.append(
            f"Materials: substrate={materials.get('substrate', '?')}, "
            f"electrode={materials.get('electrode_material', '?')}, "
            f"encapsulation={materials.get('encapsulation', '?')}."
        )

    fab = design.get("fabrication", {})
    steps = fab.get("process_steps", [])
    if steps:
        parts.append(f"Fabrication: {len(steps)} steps.")

    return " ".join(parts)
