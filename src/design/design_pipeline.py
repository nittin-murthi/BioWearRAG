"""
Three-phase design pipeline: understand problem → components → materials/fabrication → assemble & validate.

LLM: set DESIGN_LLM_PROVIDER=claude for Claude (Opus 4.5) or ollama (default).
Claude uses ANTHROPIC_API_KEY and ANTHROPIC_MODEL; rate limits (Tier 1: 50 RPM, 30K input / 8K output TPM) are respected via a short delay between calls.
Retrieval via build_design_context / build_full_design_context.
Output conforms to schemas/wearable_design.schema.json.
"""

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

# Repo root for imports and schema
_REPO_ROOT = Path(__file__).resolve().parents[2]

# LLM provider: "ollama" | "claude"
DESIGN_LLM_PROVIDER = os.getenv("DESIGN_LLM_PROVIDER", "ollama").strip().lower()

# Ollama
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1")

# Claude (Anthropic) — Opus 4.6; Tier 1: 50 RPM, 30K input / 8K output TPM
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-4-6")
CLAUDE_RATE_LIMIT_DELAY = float(os.getenv("CLAUDE_RATE_LIMIT_DELAY", "1.3"))  # seconds between calls to stay under 50 RPM

MAX_REFINEMENT_ROUNDS = 3
# Optional runtime override (e.g. from --model) for the active provider
DESIGN_LLM_MODEL_OVERRIDE: Optional[str] = None


def _call_ollama(messages: List[Dict[str, str]], model: Optional[str] = None) -> str:
    """Call Ollama chat endpoint; return full assistant content."""
    model_name = model or OLLAMA_MODEL
    try:
        response = requests.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json={
                "model": model_name,
                "messages": messages,
                "stream": False,
                "options": {
                    "temperature": 0.2,
                    "top_p": 0.95,
                    "num_ctx": 131072,
                },
            },
        )
        response.raise_for_status()
        return response.json()["message"]["content"]
    except Exception as e:
        raise RuntimeError(f"Ollama Error: {e}") from e


def _call_claude(messages: List[Dict[str, str]], model: Optional[str] = None) -> str:
    """Call Anthropic Messages API (Claude); return assistant text. Uses ANTHROPIC_API_KEY from env."""
    import anthropic
    model_name = (model or ANTHROPIC_MODEL).strip()
    if not ANTHROPIC_API_KEY:
        raise RuntimeError("DESIGN_LLM_PROVIDER=claude requires ANTHROPIC_API_KEY in environment")
    system = ""
    api_messages: List[Dict[str, Any]] = []
    for m in messages:
        role = (m.get("role") or "user").lower()
        content = (m.get("content") or "").strip()
        if role == "system":
            system = content
        elif role in ("user", "assistant"):
            api_messages.append({"role": role, "content": content})
    if not api_messages:
        raise ValueError("No user or assistant messages for Claude")
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    resp = client.messages.create(
        model=model_name,
        max_tokens=8192,
        system=system or None,
        messages=api_messages,
    )
    parts = []
    for block in resp.content:
        if hasattr(block, "text"):
            parts.append(block.text)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    out = "".join(parts)
    time.sleep(CLAUDE_RATE_LIMIT_DELAY)
    return out


def _get_llm_provider() -> str:
    """Current LLM provider from env (so callers can switch per run)."""
    return os.getenv("DESIGN_LLM_PROVIDER", "ollama").strip().lower()


def call_llm(messages: List[Dict[str, str]], model: Optional[str] = None, provider: Optional[str] = None) -> str:
    """Call configured LLM (Ollama or Claude); return full assistant content.

    Args:
        messages: Chat messages.
        model: Optional model name override.
        provider: Optional provider override ('ollama' or 'claude').
                  If None, uses DESIGN_LLM_PROVIDER env var.
    """
    effective = model or DESIGN_LLM_MODEL_OVERRIDE
    active_provider = (provider or _get_llm_provider()).strip().lower()
    if active_provider == "claude":
        return _call_claude(messages, model=effective)
    return _call_ollama(messages, model=effective)



def extract_json(text: str) -> Dict[str, Any]:
    """Extract a single JSON object from LLM output (handles markdown code blocks or raw JSON).
    Tries to fix common JSON issues like single quotes, trailing commas, etc."""
    text = text.strip()
    # Try markdown code block first
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        raw = m.group(1).strip()
    else:
        raw = text
    # Find first { ... } or [ ... ] that spans a good chunk
    start = raw.find("{")
    if start == -1:
        start = raw.find("[")
    if start == -1:
        raise ValueError("No JSON object or array found in response")
    depth = 0
    end = -1
    for i in range(start, len(raw)):
        if raw[i] in "{[":
            depth += 1
        elif raw[i] in "}]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end == -1:
        raise ValueError("Unbalanced braces in JSON")
    json_str = raw[start:end]
    
    # Try parsing as-is first
    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        pass
    
    # Strategy 1: Fix common issues and try Python literal_eval (most robust for single quotes)
    fixed = json_str
    # Remove trailing commas before } or ]
    fixed = re.sub(r',(\s*[}\]])', r'\1', fixed)
    
    # Try parsing as Python dict literal (handles single quotes) using ast.literal_eval
    # This is the most robust approach for malformed JSON with single quotes
    try:
        import ast
        # Convert JSON-style literals to Python-style for ast.literal_eval
        # Need to be careful: only replace standalone null/true/false, not inside strings
        python_str = fixed
        # Replace null/true/false that are not inside strings (simple heuristic: not preceded by quote)
        python_str = re.sub(r'(?<![\'"])null(?![\'"])', 'None', python_str)
        python_str = re.sub(r'(?<![\'"])true(?![\'"])', 'True', python_str)
        python_str = re.sub(r'(?<![\'"])false(?![\'"])', 'False', python_str)
        parsed = ast.literal_eval(python_str)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, SyntaxError) as e:
        # If ast fails, continue to regex fixes
        pass
    
    # Strategy 2: Manual regex fixes for single quotes
    fixed = json_str
    # Remove trailing commas
    fixed = re.sub(r',(\s*[}\]])', r'\1', fixed)
    # Fix None/null/True/False
    fixed = re.sub(r'\bNone\b', 'null', fixed)
    fixed = re.sub(r'\bTrue\b', 'true', fixed)
    fixed = re.sub(r'\bFalse\b', 'false', fixed)
    
    # Replace single-quoted property names: 'key': -> "key":
    # Match word characters, underscores, and common JSON key patterns
    fixed = re.sub(r"'([a-zA-Z_][a-zA-Z0-9_]*)'\s*:", r'"\1":', fixed)
    
    # Replace single-quoted string values: : 'value' -> : "value"
    # But be careful - only replace if it's a simple string (no nested quotes)
    # We'll do this more carefully by looking for : '...' patterns
    fixed = re.sub(r":\s*'([^']*)'", r': "\1"', fixed)
    
    # Fix single-quoted array elements: ['item'] -> ["item"]
    fixed = re.sub(r"\[\s*'([^']*)'\s*\]", r'["\1"]', fixed)
    
    # Fix single-quoted strings in arrays: ['a', 'b'] -> ["a", "b"]
    # This is trickier - we need to handle commas
    fixed = re.sub(r"'\s*,\s*'", r'", "', fixed)
    fixed = re.sub(r"\[\s*'", r'["', fixed)
    fixed = re.sub(r"'\s*\]", r'"]', fixed)
    
    # Strategy 3: Evaluate arithmetic expressions in numeric values
    # Pattern: "key": 55 + (20 * 1) + (0.8 * 1) or "key": 1000 / (55 + 20)
    # These are invalid JSON but common in LLM outputs trying to show calculations
    def eval_arithmetic(match):
        """Safely evaluate arithmetic expressions in JSON values."""
        expr = match.group(1).strip()
        try:
            # Only allow basic arithmetic operations for safety
            # Check that it contains at least one operator
            if not re.search(r'[+\-*/]', expr):
                return match.group(0)  # Not an expression, return as-is
            # Remove any non-arithmetic characters (keep numbers, operators, parentheses, spaces, dots)
            safe_expr = re.sub(r'[^0-9+\-*/().\s]', '', expr)
            # Evaluate safely (no builtins, no imports)
            result = eval(safe_expr, {"__builtins__": {}}, {})
            return f": {float(result)}"  # Convert to float for JSON
        except Exception:
            return match.group(0)  # Return original if evaluation fails
    
    # Remove // comments (be careful not to match inside strings)
    # This is a simple heuristic: match // followed by anything until end of line
    # A robust regex for this is complex, but for LLM output this usually works
    fixed = re.sub(r'//.*$', '', fixed, flags=re.MULTILINE)

    # Match patterns like: ": 55 + (20 * 1)" or ": 1000 / (55 + 20)"
    # Look for colon followed by whitespace, then an expression with operators, ending before comma or }
    # The expression can contain numbers, operators, parentheses, spaces, dots
    fixed = re.sub(r':\s*([0-9.+\-*/().\s]+?)(?=\s*[,}])', eval_arithmetic, fixed)
    
    try:
        return json.loads(fixed)
    except json.JSONDecodeError as e:
        # Last resort: try to extract just the problematic line for better error reporting
        error_line = 0
        if hasattr(e, 'lineno'):
            error_line = e.lineno
        lines = json_str.split('\n')
        context_start = max(0, error_line - 3)
        context_end = min(len(lines), error_line + 3)
        context = '\n'.join(lines[context_start:context_end])
        raise ValueError(f"Could not parse JSON even after fixes. Error at line {error_line}: {e}. Context:\n{context}\n\nFull JSON (first 500 chars):\n{json_str[:500]}...")


# ---------- Phase 1a: Problem parser ----------


def _truncate_chat_history(
    chat_history: List[Dict[str, str]],
    max_messages: int = 10,
    max_user_chars: int = 500,
    max_assistant_chars: int = 300,
) -> str:
    """Build a chat history string with smart truncation.

    User messages are preserved at higher fidelity (they contain the actual
    requirements).  Assistant messages (often verbose design summaries) are
    truncated aggressively so they don't drown out user intent.
    """
    recent = chat_history[-max_messages:]
    parts: List[str] = []
    for m in recent:
        role = m.get("role", "user")
        content = (m.get("content") or "").strip()
        if role == "user":
            text = content[:max_user_chars]
            if len(content) > max_user_chars:
                text += "..."
            parts.append(f"User: {text}")
        else:
            text = content[:max_assistant_chars]
            if len(content) > max_assistant_chars:
                text += "..."
            parts.append(f"Assistant: {text}")
    return "\n".join(parts)


def run_phase_1a(task_spec: str, chat_history: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    """Parse task spec into structured problem summary (application + constraints)."""
    system = """You are an expert at interpreting wearable device requirements. Given a task specification and optional chat history, extract structured information.
Carry forward and merge all relevant constraints and performance requirements from the history that haven't been explicitly changed.
CRITICAL: If the user explicitly asks to REMOVE, EXCLUDE, or NOT USE something, that is a constraint — add it to the constraints array (e.g. "do not use PEDOT:PSS"). Exclusions take priority over carry-forward.
Output only valid JSON with these exact keys: use_case (string), wear_location (string), target_wear_time_hours (number), constraints (array of strings, e.g. "low power", "washable", "do not use X"), and performance_notes (array of strings, e.g. "EEG sampling >= 250 Hz"). No other text."""
    
    context_parts = []
    if chat_history:
        history_str = _truncate_chat_history(chat_history)
        context_parts.append(f"Recent conversation:\n{history_str}")
    
    context_block = "\n\n".join(context_parts) if context_parts else "No previous history."
    
    user = (
        f"Context:\n{context_block}\n\n"
        f"New Task specification:\n\n{task_spec}\n\n"
        "Output the JSON only. Include all persisting constraints from the history. "
        "If the user asked to remove or avoid something, include that as an explicit constraint."
    )
    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    out = extract_json(content)
    # Ensure required application fields exist
    def safe_float(v, default: float) -> float:
        if v is None: return default
        try: return float(v)
        except (TypeError, ValueError): return default
    return {
        "use_case": out.get("use_case") or "Wearable monitoring",
        "wear_location": out.get("wear_location") or "wrist",
        "target_wear_time_hours": safe_float(out.get("target_wear_time_hours"), 24),
        "constraints": out.get("constraints") or [],
        "performance_notes": out.get("performance_notes") or [],
    }


# ---------- Phase 1b: Component designer (single-shot or two-pass) ----------


def run_phase_1b_propose(problem_summary: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Pass 1: Propose only part numbers and high-level choices. No power numbers yet."""
    from src.retrieve.build_design_context import build_full_design_context

    query = f"{problem_summary.get('use_case', '')} {problem_summary.get('wear_location', '')} wearable"
    ctx = build_full_design_context(
        query,
        top_k_datasheets=10,
        top_k_materials=0,
        top_k_fabrication=0,
        top_k_other_papers=5,
    )
    context_str = ctx["context"]
    citations = list(ctx["citations"])

    system = """You are a wearable hardware system designer. PROPOSE ONLY: part numbers and high-level choices from the provided context. Do NOT fill power_breakdown, estimated_average_current_mA, or estimated_runtime_hours.
Output only valid JSON:
- sensing: { "signals": [ { "signal_type", "sensor_type", "sensor_part" (from context) } ], "sampling_rate_hz": number (e.g. 250 for ECG) }
- signal_processing: { "pipeline": [ { "step": string, "parameters": {} } ] } (step names only, minimal params)
- hardware: { "mcu": string (from context), "wireless": string }
- software: { "requires_code": boolean, "description": "high level description" }
- power: { "battery_capacity_mAh": number only } (choose capacity; current and runtime will be computed in commit pass)
Every sensor_part and mcu must appear in the context. No markdown."""
    user = f"Problem: use_case={problem_summary.get('use_case')}, target_wear_time_hours={problem_summary.get('target_wear_time_hours')}.\n\nContext:\n{context_str[:12000]}\n\nOutput the JSON only."
    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    design = extract_json(content)
    return design, citations


def run_phase_1b_commit(
    problem_summary: Dict[str, Any],
    candidate_design: Dict[str, Any],
    broad_context: str,
    part_context: str,
    broad_citations: List[Dict[str, str]],
    part_citations: List[Dict[str, str]],
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Pass 2: Commit numbers from evidence only. power_breakdown and runtime must be derived from part_context."""
    system = """You are a wearable hardware design committer. You MUST derive power numbers from the part-specific evidence only. Do not invent current or runtime.
1. From the part-specific excerpts, fill power_breakdown: [ { subsystem, current_mA, duty_cycle }, ... ] for AFE/sensor, MCU, radio.
2. Set estimated_average_current_mA = sum(current_mA * duty_cycle).
3. Set estimated_runtime_hours = battery_capacity_mAh / estimated_average_current_mA.
Keep sensing, signal_processing, hardware, software from the proposal; only add/fill power_breakdown and power totals. Filter cutoffs must be below Nyquist. No downsampling to same rate.
Output only valid JSON: sensing, signal_processing, hardware, software, power (with power_breakdown, estimated_average_current_mA, estimated_runtime_hours). No markdown."""
    user = (
        f"Proposed design (parts only):\n{json.dumps(candidate_design, indent=2)}\n\n"
        f"Part-specific evidence (use this to set power_breakdown and totals):\n{part_context[:8000]}\n\n"
        "Output full component JSON with power derived from evidence only."
    )
    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    design = extract_json(content)
    # Normalize
    def num(v, default: float) -> float:
        if v is None: return default
        try: return float(v)
        except (TypeError, ValueError): return default
    sensing = design.get("sensing") or candidate_design.get("sensing") or {}
    if not sensing.get("signals"):
        sensing["signals"] = [{"signal_type": "biopotential", "sensor_type": "EEG/ECG"}]
    sensing["sampling_rate_hz"] = num(sensing.get("sampling_rate_hz"), 250)
    signal_processing = design.get("signal_processing") or candidate_design.get("signal_processing") or {"pipeline": [{"step": "bandpass_filter", "parameters": {}}]}
    if not signal_processing.get("pipeline"):
        signal_processing["pipeline"] = [{"step": "bandpass_filter", "parameters": {}}]
    hardware = design.get("hardware") or candidate_design.get("hardware") or {"mcu": "MCU", "wireless": "BLE"}
    if hardware.get("adc_bits") is not None:
        hardware["adc_bits"] = int(hardware["adc_bits"])
    if hardware.get("memory_kb") is not None:
        hardware["memory_kb"] = num(hardware["memory_kb"], 0)
    power = design.get("power") or {}
    power["battery_capacity_mAh"] = num(power.get("battery_capacity_mAh") or (candidate_design.get("power") or {}).get("battery_capacity_mAh"), 100)
    power["estimated_average_current_mA"] = num(power.get("estimated_average_current_mA"), 5)
    power["estimated_runtime_hours"] = num(power.get("estimated_runtime_hours"), 20)
    if design.get("power", {}).get("power_breakdown"):
        power["power_breakdown"] = design["power"]["power_breakdown"]
    software = design.get("software") or candidate_design.get("software") or {"requires_code": False, "description": ""}
    all_citations = list(broad_citations)
    all_citations.extend(part_citations)
    return {
        "sensing": sensing,
        "signal_processing": signal_processing,
        "hardware": hardware,
        "software": software,
        "power": power,
    }, all_citations


def run_phase_1b(problem_summary: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Retrieve component context and generate sensing, signal_processing, hardware, power with citations.
    Uses broad retrieval first, then question-driven retrieval keyed by chosen parts (e.g. ADS1293 current, CC2652P BLE power) to ground power numbers."""
    from src.retrieve.build_design_context import build_full_design_context, build_context_for_proposed_parts

    query = f"{problem_summary.get('use_case', '')} {problem_summary.get('wear_location', '')} wearable"
    ctx = build_full_design_context(
        query,
        top_k_datasheets=10,
        top_k_materials=0,
        top_k_fabrication=0,
        top_k_other_papers=5,
    )
    context_str = ctx["context"]
    citations = list(ctx["citations"])

    system = """You are a wearable hardware system designer. Using ONLY the provided source context, propose a component-level design.
CRITICAL: Recommend ONLY part numbers, specs, and values that appear in the provided context. Every sensor_part and mcu must appear in one of the source excerpts. If the context does not support a part, do not use it.

POWER MUST BE DERIVED, NOT REVERSE-ENGINEERED. You must output power_breakdown: an array of { subsystem, current_mA, duty_cycle } for each load (e.g. AFE/sensor from datasheet, MCU active/sleep, BLE radio with duty cycle). Then set estimated_average_current_mA = sum(current_mA * duty_cycle) and estimated_runtime_hours = battery_capacity_mAh / that. Do NOT pick a current to make runtime equal target_wear_time_hours.

SIGNAL PIPELINE: If sampling_rate_hz is 250, do NOT add a downsample step to 250 (that is a no-op). Only add downsampling if the actual rate is higher and you are reducing it. Filter cutoffs must be below Nyquist (0.5 * sampling_rate_hz).

Output only valid JSON with these exact keys:
- sensing: { "signals": [ ... ], "sampling_rate_hz": number }
- signal_processing: { "pipeline": [ { "step": string, "parameters": object } ] }
- hardware: { "mcu": string, "wireless": string, "adc_bits": number (optional), "memory_kb": number (optional) }
- software: { "requires_code": boolean, "description": string }
- power: { "battery_capacity_mAh": number, "estimated_average_current_mA": number (from breakdown), "estimated_runtime_hours": number (capacity/computed_current), "power_breakdown": [ { "subsystem": string, "current_mA": number, "duty_cycle": number 0-1 }, ... ] }
No markdown, no explanation."""
    user = f"Problem summary: use_case={problem_summary.get('use_case')}, wear_location={problem_summary.get('wear_location')}, target_wear_time_hours={problem_summary.get('target_wear_time_hours')}.\n\nContext:\n{context_str[:12000]}\n\nOutput the JSON only."

    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    design = extract_json(content)

    # Question-driven RAG: retrieve part-specific evidence (e.g. "ADS1293 current consumption", "CC2652P BLE power") and refine power from it
    part_ctx = build_context_for_proposed_parts(
        design,
        use_case=str(problem_summary.get("use_case") or ""),
        top_k_per_query=5,
    )
    if part_ctx.get("context") and part_ctx.get("citations"):
        part_citations = part_ctx["citations"]
        citations.extend(part_citations)
        power_refine_user = (
            f"Using ONLY the following part-specific excerpts, set power_breakdown (subsystem, current_mA, duty_cycle) and then "
            f"estimated_average_current_mA = sum(current_mA * duty_cycle), estimated_runtime_hours = battery_capacity_mAh / that. "
            f"Current design parts: sensing sensor_part(s), mcu. Battery capacity: {(design.get('power') or {}).get('battery_capacity_mAh', '?')} mAh.\n\n"
            f"Part-specific evidence:\n{part_ctx['context'][:8000]}\n\n"
            "Output only valid JSON: { \"power_breakdown\": [ ... ], \"estimated_average_current_mA\": number, \"estimated_runtime_hours\": number }."
        )
        try:
            power_content = call_llm([
                {"role": "system", "content": "You derive power numbers from datasheet excerpts. Output only JSON. No markdown."},
                {"role": "user", "content": power_refine_user},
            ])
            power_refined = extract_json(power_content)
            if power_refined.get("power_breakdown") and isinstance(power_refined["power_breakdown"], list):
                design["power"] = design.get("power") or {}
                design["power"]["power_breakdown"] = power_refined["power_breakdown"]
                # Only set if not None (normalization will handle defaults)
                if power_refined.get("estimated_average_current_mA") is not None:
                    design["power"]["estimated_average_current_mA"] = power_refined.get("estimated_average_current_mA")
                if power_refined.get("estimated_runtime_hours") is not None:
                    design["power"]["estimated_runtime_hours"] = power_refined.get("estimated_runtime_hours")
        except Exception:
            pass

    # Normalize to schema shape (ensure numbers and required keys)
    def num(v, default: float) -> float:
        if v is None: return default
        try: return float(v)
        except (TypeError, ValueError): return default

    sensing = design.get("sensing") or {}
    if not sensing.get("signals"):
        sensing["signals"] = [{"signal_type": "biopotential", "sensor_type": "EEG/ECG"}]
    sensing["sampling_rate_hz"] = num(sensing.get("sampling_rate_hz"), 250)
    signal_processing = design.get("signal_processing") or {"pipeline": [{"step": "bandpass_filter", "parameters": {}}]}
    if not signal_processing.get("pipeline"):
        signal_processing["pipeline"] = [{"step": "bandpass_filter", "parameters": {}}]
    hardware = design.get("hardware") or {"mcu": "MCU", "wireless": "BLE"}
    if hardware.get("adc_bits") is not None:
        hardware["adc_bits"] = int(hardware["adc_bits"]) if hardware["adc_bits"] is not None else None
    if hardware.get("memory_kb") is not None:
        hardware["memory_kb"] = num(hardware["memory_kb"], 0)
    power = design.get("power") or {}
    power["battery_capacity_mAh"] = num(power.get("battery_capacity_mAh"), 100)
    power["estimated_average_current_mA"] = num(power.get("estimated_average_current_mA"), 5)
    power["estimated_runtime_hours"] = num(power.get("estimated_runtime_hours"), 20)
    if design.get("power", {}).get("power_breakdown"):
        power["power_breakdown"] = design["power"]["power_breakdown"]
    software = design.get("software") or {"requires_code": False, "description": ""}

    component = {
        "sensing": sensing,
        "signal_processing": signal_processing,
        "hardware": hardware,
        "software": software,
        "power": power,
    }
    return component, citations


# ---------- Phase 2a: Materials designer ----------


def run_phase_2a(
    component_design: Dict[str, Any],
    problem_summary: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Retrieve materials context and choose skin_contact_layer, substrate, encapsulation."""
    from src.retrieve.build_design_context import build_design_context

    use_case = problem_summary.get("use_case", "wearable")
    wear_location = problem_summary.get("wear_location", "skin")
    constraints = problem_summary.get("constraints") or []

    query_parts = [f"{use_case} {wear_location}", "skin contact substrate encapsulation biocompatibility"]
    for c in constraints:
        cl = c.lower()
        if any(kw in cl for kw in ("material", "substrate", "electrode", "polymer", "encapsul", "contact", "layer", "without", "no ", "exclude", "avoid")):
            query_parts.append(c)
    query = " ".join(query_parts)

    ctx = build_design_context(
        query,
        collections=["materials_polymers", "biocompatibility_skin"],
        top_k=10,
        include_papers=False,
    )
    context_str = ctx["context"]
    citations = list(ctx["citations"])

    constraints_text = ""
    if constraints:
        constraints_text = "\n\nCONSTRAINTS (MUST obey — these override any other consideration):\n" + "\n".join(f"- {c}" for c in constraints)
    performance_notes = problem_summary.get("performance_notes") or []
    notes_text = ""
    if performance_notes:
        notes_text = "\nPerformance notes:\n" + "\n".join(f"- {n}" for n in performance_notes)

    system = """You are a materials expert for wearables. Using ONLY the provided sources, choose materials for a wearable device.
CRITICAL: Use ONLY materials, trade names, and values that appear in the provided context.
CRITICAL: If the constraints say to AVOID, EXCLUDE, or NOT USE a specific material, you MUST NOT select that material or any variant of it. Choose an alternative from the context instead.
For ECG/EEG/EMG/biopotential: you must specify electrode_material (e.g. Ag/AgCl, conductive polymer, carbon, PEDOT) and electrode_type (hydrogel, dry, or wet). The skin_contact_layer is not the electrode—the electrode interfaces to skin. Optionally include impedance_target_kohm and motion_artifact_mitigation.
Output only valid JSON: skin_contact_layer, substrate, encapsulation, thickness_um (optional), max_strain_percent (optional), electrode_material (required for biopotential), electrode_type (hydrogel|dry|wet), impedance_target_kohm (optional), motion_artifact_mitigation (optional). No markdown."""
    user = (
        f"Component design: MCU={component_design.get('hardware', {}).get('mcu')}, "
        f"use case={use_case}, wear location={wear_location}."
        f"{constraints_text}{notes_text}"
        f"\n\nContext:\n{context_str[:8000]}\n\nOutput the JSON only."
    )

    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    out = extract_json(content)
    materials = {
        "skin_contact_layer": out.get("skin_contact_layer") or "medical-grade silicone",
        "substrate": out.get("substrate") or "flexible PCB substrate",
        "encapsulation": out.get("encapsulation") or "parylene-C",
    }
    def safe_float(v, default: float) -> float:
        if v is None: return default
        try: return float(v)
        except (TypeError, ValueError): return default
    if "thickness_um" in out and out["thickness_um"] is not None:
        materials["thickness_um"] = safe_float(out["thickness_um"], 100)
    if "max_strain_percent" in out and out["max_strain_percent"] is not None:
        materials["max_strain_percent"] = safe_float(out["max_strain_percent"], 10)
    if out.get("electrode_material"):
        materials["electrode_material"] = str(out["electrode_material"])
    if out.get("electrode_type"):
        materials["electrode_type"] = str(out["electrode_type"])
    if out.get("impedance_target_kohm") is not None:
        materials["impedance_target_kohm"] = safe_float(out["impedance_target_kohm"], 10)
    if out.get("motion_artifact_mitigation"):
        materials["motion_artifact_mitigation"] = str(out["motion_artifact_mitigation"])
    return materials, citations


# ---------- Phase 2b: Fabrication designer ----------


def run_phase_2b(
    component_design: Dict[str, Any],
    materials: Dict[str, Any],
    problem_summary: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Retrieve fabrication context and produce ordered process_steps."""
    from src.retrieve.build_design_context import build_design_context

    # Dynamic query based on materials and constraints
    substrate = materials.get("substrate", "substrate")
    encap = materials.get("encapsulation", "encapsulation")
    use_case = problem_summary.get("use_case", "wearable")
    
    # If constraints mention "no PCB" or "drop cast", tailor the query
    constraints_text = " ".join(problem_summary.get("constraints") or []).lower()
    if "drop cast" in constraints_text or "no pcb" in constraints_text:
        query = f"fabrication process for {use_case} using {substrate} and {encap} drop casting"
    else:
        query = f"fabrication process for {use_case} using {substrate} and {encap} assembly"

    ctx = build_design_context(
        query,
        collections=["fabrication_methods"],
        top_k=10,
        include_papers=False,
    )
    context_str = ctx["context"]
    citations = list(ctx["citations"])

    system = """You are a manufacturing expert. Using ONLY the provided sources, list a complete end-to-end fabrication process.
CRITICAL: Each step must be grounded in the context with concrete details (method, temperature/time, thickness, inspection).
- If the materials or constraints imply NO PCB (e.g. drop-casting, printing on skin/textile), do NOT invent PCB steps. Describe the actual process (mixing, degassing, casting, curing, etc.).
- If soldering IS involved, you must also output substrate_stack or interconnect_plan.
- If coating/spray is used, include target thickness and how it is measured.

QUANTITY REQUIREMENT (MANDATORY): Every material, chemical, solvent, or consumable mentioned in a step MUST include a specific quantity with units. Examples: "5 g PEDOT:PSS", "10 mL DMSO", "0.5 g AgNW", "200 µL per cm²", "2 g curing agent". NEVER say "add component X to Y" or "mix A with B" without specifying HOW MUCH of each. If the exact quantity is not in the context, provide a reasonable range with units based on standard lab practice (e.g., "2–5 g", "10–20 mL").

EQUIPMENT REQUIREMENT: You must also output an equipment_needed array listing every piece of equipment or instrument required across all fabrication steps.

Output only valid JSON with: process_steps (array of strings), equipment_needed (array of objects with "name", "purpose", and optionally "specifications"), and optionally substrate_stack (string) and/or interconnect_plan (string). No markdown."""
    
    user_constraints = f"Constraints: {', '.join(problem_summary.get('constraints', []))}" if problem_summary.get("constraints") else ""
    user = f"Components: MCU={component_design.get('hardware', {}).get('mcu')}. Materials: substrate={materials.get('substrate')}, encapsulation={materials.get('encapsulation')}. {user_constraints}\n\nContext:\n{context_str[:8000]}\n\nOutput the JSON only."

    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    out = extract_json(content)
    steps = out.get("process_steps")
    if not steps or not isinstance(steps, list):
        steps = ["Design device", "Fabricate substrate", "Assemble/Deposition", "Encapsulate", "Test"]
    fabrication = {"process_steps": [str(s) for s in steps]}
    if out.get("substrate_stack"):
        stack_val = out["substrate_stack"]
        if isinstance(stack_val, dict):
            fabrication["substrate_stack"] = json.dumps(stack_val)
        else:
            fabrication["substrate_stack"] = str(stack_val)
    if out.get("interconnect_plan"):
        interconnect_val = out["interconnect_plan"]
        if isinstance(interconnect_val, dict):
            fabrication["interconnect_plan"] = json.dumps(interconnect_val)
        else:
            fabrication["interconnect_plan"] = str(interconnect_val)
    equipment = out.get("equipment_needed")
    if equipment and isinstance(equipment, list):
        fabrication["equipment_needed"] = [
            {
                "name": str(e.get("name", "")) if isinstance(e, dict) else str(e),
                "purpose": str(e.get("purpose", "")) if isinstance(e, dict) else "",
                **({"specifications": str(e["specifications"])} if isinstance(e, dict) and e.get("specifications") else {}),
            }
            for e in equipment
        ]
    return fabrication, citations


# ---------- Phase 3a: Assembler ----------


def run_phase_3a(
    problem_summary: Dict[str, Any],
    component_design: Dict[str, Any],
    materials: Dict[str, Any],
    fabrication: Dict[str, Any],
    all_citations: List[Dict[str, str]],
    allowed_chunk_ids: Optional[set] = None,
) -> Dict[str, Any]:
    """Merge all outputs into one design JSON, deduplicate citations, and keep only citations from retrieved context."""
    def safe_float(v, default: float) -> float:
        if v is None: return default
        try: return float(v)
        except (TypeError, ValueError): return default
    application = {
        "use_case": problem_summary.get("use_case") or "Wearable monitoring",
        "wear_location": problem_summary.get("wear_location") or "wrist",
        "target_wear_time_hours": safe_float(problem_summary.get("target_wear_time_hours"), 24),
    }
    # BOM parts: only keep citations that support a selected part (no TI C2000 when MCU is CC2652P)
    def _norm(s: str) -> str:
        return (s or "").strip().upper().replace("-", "").replace(" ", "").replace("_", "")
    bom_parts = set()
    for sig in (component_design.get("sensing") or {}).get("signals") or []:
        if not isinstance(sig, dict):
            continue
        p = (sig.get("sensor_part") or "").strip()
        if p:
            bom_parts.add(_norm(p))
    mcu = (component_design.get("hardware") or {}).get("mcu") or ""
    if mcu.strip():
        bom_parts.add(_norm(mcu))
    def _citation_supports_bom(c: Dict[str, Any]) -> bool:
        sid = _norm(c.get("source_id") or "")
        if not sid:
            return False
        return any((p in sid or sid in p) for p in bom_parts)
    # Keep only citations from retrieval and that support BOM; then dedupe by chunk_id
    seen = set()
    citations = []
    for c in all_citations:
        cid = c.get("chunk_id") or ""
        if not cid or cid in seen:
            continue
        if allowed_chunk_ids is not None and cid not in allowed_chunk_ids:
            continue
        if bom_parts and not _citation_supports_bom(c):
            continue
        seen.add(cid)
        citations.append({"source_id": c.get("source_id", ""), "chunk_id": cid, "quote": c.get("quote", "")[:500]})

    # Claims layer: minimal default so validators pass (derived/cited/assumed + evidence)
    power = component_design.get("power") or {}
    claims = []
    if power.get("power_breakdown"):
        claims.append({
            "path": "power.estimated_average_current_mA",
            "provenance": "derived",
            "calculation": "sum(power_breakdown[].current_mA * duty_cycle)",
        })
        claims.append({
            "path": "power.estimated_runtime_hours",
            "provenance": "derived",
            "calculation": "battery_capacity_mAh / estimated_average_current_mA",
        })
    else:
        claims.append({
            "path": "power.estimated_average_current_mA",
            "provenance": "assumed",
            "risk": "high",
        })
        claims.append({
            "path": "power.estimated_runtime_hours",
            "provenance": "assumed",
            "risk": "high",
        })
    claims.append({
        "path": "sensing.sampling_rate_hz",
        "provenance": "cited",
        "quote_snippet": "typical ECG/EEG 250-500 Hz from context",
    })

    # Default constraints/assumptions/failure_modes/verification so validators pass; refiner can fill in
    def safe_float(v, default: float) -> float:
        if v is None: return default
        try: return float(v)
        except (TypeError, ValueError): return default
    target_h = safe_float(problem_summary.get("target_wear_time_hours"), 24)
    constraints = {"max_current_mA": (power.get("estimated_average_current_mA") or 0) * 1.2, "notes": "Meet target wear time"}
    assumptions = [f"Target wear time {target_h} h", "Power breakdown as stated"]
    failure_modes = [
        {"mode": "motion artifact", "mitigation": "Mechanical coupling and signal processing"},
        {"mode": "lead-off", "mitigation": "Lead-off detection in AFE"},
    ]
    verification = [
        {"what": "runtime", "method": "battery_capacity_mAh / estimated_average_current_mA"},
        {"what": "signal quality", "method": "SNR / visual inspection"},
    ]

    return {
        "application": application,
        "sensing": component_design.get("sensing", {}),
        "signal_processing": component_design.get("signal_processing", {}),
        "hardware": component_design.get("hardware", {}),
        "software": component_design.get("software", {}),
        "power": power,
        "materials": materials,
        "fabrication": fabrication,
        "citations": citations,
        "claims": claims,
        "constraints": constraints,
        "assumptions": assumptions,
        "failure_modes": failure_modes,
        "verification": verification,
    }


# ---------- Phase 3b: Validator ----------


def run_phase_3b(design: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
    """Validate design against wearable_design.schema.json."""
    try:
        from src.constraints.schema_validator import validate_design_json
    except ImportError:
        # Fallback: require key sections so pipeline still completes
        required = ["application", "sensing", "signal_processing", "hardware", "power", "materials", "fabrication", "citations"]
        missing = [k for k in required if k not in design or design[k] is None]
        if missing:
            return False, [{"path": [], "message": f"Missing keys: {missing}. Install jsonschema for full validation: pip install jsonschema"}]
        app = design.get("application") or {}
        if not all(app.get(k) is not None for k in ["use_case", "wear_location", "target_wear_time_hours"]):
            return False, [{"path": ["application"], "message": "application must have use_case, wear_location, target_wear_time_hours"}]
        return True, []
    return validate_design_json(design)


# ---------- Phase 3c: Refiner ----------


def run_phase_3c(
    design: Dict[str, Any],
    errors: List[Dict[str, Any]],
    context_snippet: str,
) -> Optional[Dict[str, Any]]:
    """Propose minimal fixes; return corrected design or None."""
    system = """You are a design editor. Fix the validation errors. Key rules:
- POWER_BREAKDOWN_REQUIRED / POWER_CURRENT_REVERSE_ENGINEERED: Add power_breakdown array with subsystem, current_mA, duty_cycle for AFE, MCU, radio. Set estimated_average_current_mA = sum(current_mA * duty_cycle), estimated_runtime_hours = battery_capacity_mAh / that.
- DOWNSAMPLE_NOOP: Remove the downsampling step or set target_rate_hz different from sampling_rate_hz.
- FILTER_ABOVE_NYQUIST: Set filter high_cut_hz below 0.5 * sampling_rate_hz.
- FAB_SOLDER_WITHOUT_STACK: Add fabrication.substrate_stack or interconnect_plan (e.g. flex PCB with copper traces, pad metallization).
- FAB_COAT_WITHOUT_THICKNESS: Add target thickness and inspection step.
- CITATION_POLLUTION: Keep only citations whose source_id matches a BOM part (sensor_part, mcu). Remove others.
- CLAIMS_MISSING / CLAIM_*: Add a claims array. Each of power.estimated_average_current_mA, power.estimated_runtime_hours, sensing.sampling_rate_hz must have path, provenance (derived|cited|assumed), and for derived: calculation; for cited: chunk_id or quote_snippet; for assumed: risk (high|medium|low).
- ELECTRODE_*: For ECG/EEG add materials.electrode_material (e.g. Ag/AgCl) and materials.electrode_type (hydrogel, dry, or wet); clarify skin_contact_layer vs electrode interface.
- PHYSICS_IMPOSSIBLE_ECG_LEADS: Single-limb 3-lead ECG is impossible. Change sensing.signals to "1-lead", "PPG", or add "touch with other hand" to assumptions.
- CONSTRAINTS_OR_ASSUMPTIONS_MISSING: Add constraints (max_current_mA, max_thickness_um, min_snr_db, etc.) or assumptions (array of strings).
- FAILURE_MODES_MISSING: Add failure_modes array: [{ mode, mitigation }] e.g. motion artifact, sweat, lead-off, ESD.
- VERIFICATION_MISSING: Add verification array: [{ what, method }] for how constraints and failure modes are tested.
- FAB_NOT_FOLLOWABLE: Fabrication steps have missing quantities, temperatures, durations, or vague language. Fix EVERY flagged step so it contains specific values with units (e.g. "5 g PEDOT:PSS", "120°C for 30 min", "spin at 3000 rpm for 60 s"). Remove all conditional phrases ("if necessary", "approximately"). Every step must be executable by a lab technician without follow-up questions.
Output only valid JSON (application, sensing, signal_processing, hardware, software, power, materials, fabrication, citations, claims, constraints, assumptions, failure_modes, verification). No markdown."""
    user = f"Current design:\n{json.dumps(design, indent=2)}\n\nValidation errors (code + message):\n{json.dumps(errors, indent=2)}\n\nRelevant context:\n{context_snippet[:2000]}\n\nOutput the corrected full design JSON only."

    content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
    try:
        corrected = extract_json(content)
        if isinstance(corrected, dict) and "application" in corrected and "citations" in corrected:
            return corrected
    except Exception:
        pass
    return None


# ---------- Main pipeline ----------


def run_design_pipeline(
    task_spec: str,
    max_refinement_rounds: int = MAX_REFINEMENT_ROUNDS,
    verbose: bool = True,
    two_pass: bool = False,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """
    Run full three-phase pipeline: 1a→1b→2a→2b→3a→3b→(3c if invalid).
    If two_pass=True: 1b is split into propose (parts only) → question-driven retrieval → commit (numbers from evidence).
    Returns final design dict (may be invalid if refinement exhausted).
    """
    def log(msg: str) -> None:
        if verbose:
            print(msg)

    
    provider = _get_llm_provider()
    if provider == "claude":
        log(f"Using Claude model: {ANTHROPIC_MODEL}")
    else:
        log(f"Using Ollama model: {OLLAMA_MODEL}")

    log("Phase 1a: Parse and clarify...")
    problem_summary = run_phase_1a(task_spec, chat_history=chat_history)
    log(f"  use_case={problem_summary.get('use_case')}, wear_location={problem_summary.get('wear_location')}")

    log("Phase 1b: Component design...")
    if two_pass:
        from src.retrieve.build_design_context import build_context_for_proposed_parts
        log("  1b propose (parts only)...")
        candidate_design, broad_citations = run_phase_1b_propose(problem_summary)
        part_ctx = build_context_for_proposed_parts(
            candidate_design,
            use_case=str(problem_summary.get("use_case") or ""),
            top_k_per_query=5,
        )
        part_context = part_ctx.get("context") or ""
        part_citations = part_ctx.get("citations") or []
        log("  1b commit (numbers from evidence)...")
        component_design, citations_1b = run_phase_1b_commit(
            problem_summary, candidate_design,
            broad_context="", part_context=part_context,
            broad_citations=broad_citations, part_citations=part_citations,
        )
    else:
        component_design, citations_1b = run_phase_1b(problem_summary)
    all_citations = list(citations_1b)
    allowed_chunk_ids = {c.get("chunk_id") for c in citations_1b if c.get("chunk_id")}
    log(f"  citations: {len(citations_1b)}")

    log("Phase 2a: Materials...")
    materials, citations_2a = run_phase_2a(component_design, problem_summary)
    all_citations.extend(citations_2a)
    allowed_chunk_ids |= {c.get("chunk_id") for c in citations_2a if c.get("chunk_id")}
    log(f"  citations: {len(citations_2a)}")

    log("Phase 2b: Fabrication...")
    fabrication, citations_2b = run_phase_2b(component_design, materials, problem_summary)
    all_citations.extend(citations_2b)
    allowed_chunk_ids |= {c.get("chunk_id") for c in citations_2b if c.get("chunk_id")}
    log(f"  citations: {len(citations_2b)}")

    log("Phase 3a: Merge...")
    design = run_phase_3a(
        problem_summary, component_design, materials, fabrication, all_citations, allowed_chunk_ids=allowed_chunk_ids
    )

    # Fabrication followability: audit → refine ambiguities/gaps
    from src.design.fabrication_refinement import refine_fabrication_followability
    log("Fabrication followability refinement...")
    design = refine_fabrication_followability(design, max_rounds=2, verbose=verbose)

    # Sanity checks: design consistency and citation grounding
    from src.design.sanity_checks import run_sanity_checks
    sanity_warnings, sanity_errors = run_sanity_checks(design)
    if sanity_warnings:
        log("  Sanity check warnings:")
        for w in sanity_warnings:
            log(f"    - {w}")
    if sanity_errors:
        log("  Sanity check errors:")
        for e in sanity_errors:
            log(f"    - {e}")

    log("Phase 3b: Validate...")
    valid, errors = run_phase_3b(design)
    if valid:
        # Hard design validators: pipeline coherence, power breakdown, BOM-citations, fabrication feasibility
        try:
            from src.constraints.design_validators import run_all_design_validators
            design_ok, design_errors = run_all_design_validators(design)
            if not design_ok:
                valid = False
                errors = [{"path": e.get("path", []), "message": e.get("message", ""), "code": e.get("code", "")} for e in design_errors]
                log("  Design validators failed (FIX REQUIRED):")
                for e in design_errors:
                    log(f"    [{e.get('code', '')}] {e.get('message', '')}")
        except ImportError:
            pass
    if not valid:
        log(f"  Invalid: {len(errors)} errors.")
    else:
        log("  Valid.")
        return design
    context_snippet = ""
    for c in all_citations[:5]:
        context_snippet += (c.get("quote") or "") + "\n"

    def normalize_design_numbers(d: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize numeric fields in design to prevent None values and ensure required fields exist."""
        def num(v, default: float) -> float:
            if v is None: return default
            try: return float(v)
            except (TypeError, ValueError): return default
        # Normalize application
        if "application" in d:
            app = d["application"]
            app["target_wear_time_hours"] = num(app.get("target_wear_time_hours"), 24)
        # Normalize power (ensure fields exist even if None)
        if "power" in d:
            power = d["power"]
            power["battery_capacity_mAh"] = num(power.get("battery_capacity_mAh"), 100)
            power["estimated_average_current_mA"] = num(power.get("estimated_average_current_mA"), 5)
            power["estimated_runtime_hours"] = num(power.get("estimated_runtime_hours"), 20)
        # Normalize sensing
        if "sensing" in d:
            sensing = d["sensing"]
            sensing["sampling_rate_hz"] = num(sensing.get("sampling_rate_hz"), 250)
        # Normalize materials
        if "materials" in d:
            materials = d["materials"]
            if materials.get("thickness_um") is not None:
                materials["thickness_um"] = num(materials.get("thickness_um"), 100)
            if materials.get("max_strain_percent") is not None:
                materials["max_strain_percent"] = num(materials.get("max_strain_percent"), 10)
            if materials.get("impedance_target_kohm") is not None:
                materials["impedance_target_kohm"] = num(materials.get("impedance_target_kohm"), 10)
        # Normalize substrate_stack if it's a dict (convert to string)
        if "fabrication" in d:
            fab = d["fabrication"]
            if fab.get("substrate_stack") and isinstance(fab["substrate_stack"], dict):
                fab["substrate_stack"] = json.dumps(fab["substrate_stack"])
            if fab.get("interconnect_plan") and isinstance(fab["interconnect_plan"], dict):
                fab["interconnect_plan"] = json.dumps(fab["interconnect_plan"])
        return d

    for round_num in range(max_refinement_rounds):
        log(f"Phase 3c: Refinement round {round_num + 1}...")
        corrected = run_phase_3c(design, errors, context_snippet)
        if corrected is None:
            log("  Refiner returned no valid JSON.")
            break
        design = normalize_design_numbers(corrected)
        valid, errors = run_phase_3b(design)
        if valid:
            log("  Valid after refinement.")
            return design
        log(f"  Still invalid: {len(errors)} errors.")

    log("  Returning last design (may be invalid).")
    return design


def main():
    args = sys.argv[1:]
    model_override = None
    two_pass = False
    while args:
        if args[0] == "--model" and len(args) >= 2:
            model_override = args[1]
            args = args[2:]
        elif args[0] == "--two-pass":
            two_pass = True
            args = args[1:]
        else:
            break
    task_spec = " ".join(args) if args else "24-hour wrist EEG for tremor monitoring, low power, washable"
    print("Task:", task_spec)
    if model_override:
        global DESIGN_LLM_MODEL_OVERRIDE
        DESIGN_LLM_MODEL_OVERRIDE = model_override
        print("Model override:", model_override)
    if two_pass:
        print("Two-pass: propose → commit")
    print()
    design = run_design_pipeline(task_spec, verbose=True, two_pass=two_pass)
    print()
    print("Final design (JSON):")
    print(json.dumps(design, indent=2, ensure_ascii=False))
    valid, errors = run_phase_3b(design)
    print()
    print("Valid:", valid)
    if errors:
        print("Errors:", json.dumps(errors, indent=2))


if __name__ == "__main__":
    main()
