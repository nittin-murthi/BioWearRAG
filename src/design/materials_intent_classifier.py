"""
Materials-scoped intent classifier for the design chat agent.

Classifies user messages into:
- materials_design: User wants to generate or modify materials/fabrication.
- question:         User asks about materials, electrodes, substrates, fabrication.
- out_of_scope:     User asks about hardware, circuits, power, MCU, wireless.
- other:            Greetings, thanks, off-topic.

Uses Ollama by default for fast/cheap classification.
"""

import json
import os
import re
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm, extract_json
from src.design.intent_classifier import CLASSIFIER_LLM_PROVIDER, CHAT_LLM_PROVIDER


_MATERIALS_CLASSIFIER_SYSTEM = """You are a routing classifier for a MATERIALS-ONLY wearable design assistant.
This assistant ONLY handles materials science: substrates, electrodes, encapsulation, polymers, biocompatibility, fabrication processes, deposition methods, curing, and material properties.

It does NOT handle: hardware design, circuit design, MCU selection, power management, battery sizing, wireless protocols, signal processing, sensing components (PD, LED, AFE), or firmware. 

CRITICAL: If the user mentions any electronic component (e.g., "Nordic", "nRF", "ADS1293", "battery", "Bluetooth", "capacitor", "ADC", "sampling rate"), classify as "out_of_scope".

Given the user's message and optional design context, classify the intent.

Output ONLY valid JSON with these keys:
- intent: one of "materials_design", "question", "out_of_scope", "other"
- design_prompt: If intent is "materials_design", write a clean, self-contained materials design prompt. Carry forward existing materials/fabrication constraints from the context EXCEPT anything the user explicitly asked to remove, exclude, or avoid. CRITICAL: If the user asks to NOT USE or REMOVE a specific material, the design_prompt MUST include that exclusion as an explicit constraint (e.g. "Do not use PEDOT:PSS") and MUST NOT re-include the excluded material as a requirement. Exclusions take priority over carry-forward. If intent is not "materials_design", set to null.
- confidence: a float 0-1
- reasoning: one sentence explaining your classification.

Classification rules:
1. "materials_design" — the user wants to generate new materials/fabrication specs or modify existing ones.
2. "question" — the user asks about materials, fabrication, or chemistry.
3. "out_of_scope" — the user asks about hardware, electronics, software, or system-level specs. These belong to the full wearables agent.
4. "other" — greetings or off-topic.

No markdown. Output only the JSON object."""


def classify_materials_intent(
    user_message: str,
    design_summary: Optional[str] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    chat_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Classify a user message for the materials agent.

    Returns:
        {
            "intent": "materials_design" | "question" | "out_of_scope" | "other",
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
                {"role": "system", "content": _MATERIALS_CLASSIFIER_SYSTEM},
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

    # Normalize
    intent = str(result.get("intent", "question")).lower().strip()
    if intent not in ("materials_design", "question", "out_of_scope", "other"):
        intent = "question"

    design_prompt = result.get("design_prompt")
    if intent != "materials_design":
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


def summarize_materials(design: Dict[str, Any]) -> str:
    """Build a concise text summary of a design's materials and fabrication sections only."""
    parts = []

    app = design.get("application", {})
    if app:
        parts.append(
            f"Application: {app.get('use_case', 'N/A')}, "
            f"worn on {app.get('wear_location', 'N/A')}, "
            f"target {app.get('target_wear_time_hours', '?')}h wear time."
        )

    materials = design.get("materials", {})
    if materials:
        mat_parts = []
        if materials.get("substrate"):
            mat_parts.append(f"substrate={materials['substrate']}")
        if materials.get("electrode_material"):
            mat_parts.append(f"electrode={materials['electrode_material']}")
        if materials.get("electrode_type"):
            mat_parts.append(f"type={materials['electrode_type']}")
        if materials.get("encapsulation"):
            mat_parts.append(f"encapsulation={materials['encapsulation']}")
        if materials.get("skin_contact_layer"):
            mat_parts.append(f"skin_contact={materials['skin_contact_layer']}")
        if materials.get("thickness_um"):
            mat_parts.append(f"thickness={materials['thickness_um']}µm")
        if materials.get("max_strain_percent"):
            mat_parts.append(f"max_strain={materials['max_strain_percent']}%")
        parts.append(f"Materials: {', '.join(mat_parts)}.")

    fab = design.get("fabrication", {})
    steps = fab.get("process_steps", [])
    if steps:
        parts.append(f"Fabrication: {len(steps)} steps.")

    return " ".join(parts)
