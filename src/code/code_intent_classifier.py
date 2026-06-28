"""
Code agent intent classifier.

Classifies user messages into:
- code_generate: User wants to generate, modify, or debug code.
- question:      User asks a programming / coding question.
- out_of_scope:  User asks about wearable design, materials, hardware.
- other:         Greetings, thanks, off-topic.

Uses the same LLM infrastructure as other classifiers.
"""

import json
import os
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm, extract_json
from src.design.intent_classifier import CLASSIFIER_LLM_PROVIDER, CHAT_LLM_PROVIDER


_CODE_CLASSIFIER_SYSTEM = """\
You are a routing classifier for a CODE-ONLY assistant.
This assistant ONLY handles coding and programming tasks: writing code, debugging, \
data analysis scripts, machine learning pipelines, firmware, signal processing code, \
file parsing, visualization scripts, and answering programming questions.

It does NOT handle: wearable device design, materials selection, fabrication processes, \
hardware component selection, electrode design, substrate/encapsulation choices, \
power budgets, or any non-coding design task.

Given the user's message and optional context (uploaded files, prior conversation), \
classify the intent.

Output ONLY valid JSON with these keys:
- intent: one of "code_generate", "question", "out_of_scope", "other"
- code_prompt: If intent is "code_generate", write a clean, self-contained coding \
task description incorporating any relevant context from uploaded files. If intent \
is not "code_generate", set to null.
- confidence: a float 0-1
- reasoning: one sentence explaining your classification.

Classification rules:
1. "code_generate" — the user wants code written, modified, debugged, or generated \
(e.g., "write a script to...", "fix this code", "analyze this CSV", "train a model").
2. "question" — the user asks a programming question without requesting code output \
(e.g., "what does pandas groupby do?", "how does BLE GATT work in code?").
3. "out_of_scope" — the user asks about wearable design, materials, electrodes, \
fabrication, hardware selection, or other non-coding design work. These belong \
to other agents.
4. "other" — greetings, thanks, or off-topic.

No markdown. Output only the JSON object."""


def classify_code_intent(
    user_message: str,
    file_context: Optional[str] = None,
    chat_history: Optional[List[Dict[str, str]]] = None,
    chat_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Classify a user message for the code agent.

    Returns:
        {
            "intent": "code_generate" | "question" | "out_of_scope" | "other",
            "code_prompt": str | None,
            "confidence": float,
            "reasoning": str,
        }
    """
    provider = chat_provider or CLASSIFIER_LLM_PROVIDER

    context_parts = []
    if file_context:
        context_parts.append(f"Uploaded files context:\n{file_context}")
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

    context_block = "\n\n".join(context_parts) if context_parts else "No files uploaded. No prior context."

    user_prompt = (
        f"Context:\n{context_block}\n\n"
        f"User message: {user_message}\n\n"
        "Classify the intent. Output only JSON."
    )

    try:
        raw = call_llm(
            [
                {"role": "system", "content": _CODE_CLASSIFIER_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            provider=provider,
        )
        result = extract_json(raw)
    except Exception:
        return {
            "intent": "question",
            "code_prompt": None,
            "confidence": 0.3,
            "reasoning": "Classification failed; defaulting to question.",
        }

    # Normalize
    intent = str(result.get("intent", "question")).lower().strip()
    if intent not in ("code_generate", "question", "out_of_scope", "other"):
        intent = "question"

    code_prompt = result.get("code_prompt")
    if intent != "code_generate":
        code_prompt = None
    elif code_prompt is not None and not isinstance(code_prompt, str):
        code_prompt = json.dumps(code_prompt)

    confidence = 0.5
    try:
        confidence = float(result.get("confidence", 0.5))
    except (TypeError, ValueError):
        pass

    reasoning = str(result.get("reasoning", ""))

    return {
        "intent": intent,
        "code_prompt": code_prompt,
        "confidence": confidence,
        "reasoning": reasoning,
    }


def summarize_code_context(
    uploaded_files: Optional[List[Dict[str, str]]] = None,
) -> str:
    """Build a concise summary of uploaded file context for the code agent."""
    if not uploaded_files:
        return "No files uploaded."

    parts = []
    for f in uploaded_files:
        filename = f.get("filename", "unknown")
        content = f.get("content", "")
        lines = content.count("\n") + 1
        size = len(content)
        # Show first few lines as preview
        preview_lines = content.split("\n")[:5]
        preview = "\n".join(preview_lines)
        if lines > 5:
            preview += f"\n... ({lines - 5} more lines)"
        parts.append(f"📄 {filename} ({lines} lines, {size} chars):\n{preview}")

    return "\n\n".join(parts)
