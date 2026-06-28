import json
import re
from typing import Dict, Any, List, Tuple
from src.design.design_pipeline import call_llm, extract_json


# ── Structured followability audit (rule-based) ─────────────────────────


_VAGUE_PATTERNS = [
    (re.compile(r"\bif\s+(necessary|needed|required|applicable)\b", re.I), "conditional_phrase"),
    (re.compile(r"\b(possibly|optionally|may\s+need|might\s+need|consider)\b", re.I), "conditional_phrase"),
    (re.compile(r"\b(approximately|about|around|roughly|~)\s*\d", re.I), "vague_quantity"),
    (re.compile(r"\ba\s+few\s+(minutes|hours|seconds|drops|layers)\b", re.I), "vague_quantity"),
    (re.compile(r"\b(some|adequate|sufficient|appropriate|suitable)\s+(amount|quantity|volume|time)\b", re.I), "vague_quantity"),
    (re.compile(r"\b(as\s+needed|to\s+taste|until\s+done|until\s+ready)\b", re.I), "vague_endpoint"),
]

_QUANTITY_PATTERN = re.compile(
    r"\d+\.?\d*\s*"
    r"(g\b|mg\b|kg\b|mL\b|µL\b|L\b|cm\b|mm\b|µm\b|nm\b|wt\s*%|vol\s*%|%|"
    r"°C|°F|K\b|min\b|minutes?\b|hours?\b|h\b|s\b|seconds?\b|"
    r"rpm\b|Pa\b|kPa\b|MPa\b|bar\b|torr\b|mbar\b|psi\b|"
    r"mW\b|W\b|V\b|mA\b|A\b|µA\b|"
    r"Ω\b|kΩ\b|MΩ\b|Hz\b|kHz\b|MHz\b)",
    re.I,
)

_TEMP_PATTERN = re.compile(r"\d+\s*°[CF]|\d+\s*K\b", re.I)
_TIME_PATTERN = re.compile(r"\d+\.?\d*\s*(min|minutes?|hours?|h\b|s\b|seconds?)\b", re.I)


def audit_fabrication_steps(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Rule-based audit of fabrication steps for followability gaps.

    Returns a list of issues, each with:
      step_index, step_text (truncated), issue_type, detail
    """
    fab = design.get("fabrication") or {}
    steps = fab.get("process_steps") or []
    issues: List[Dict[str, Any]] = []

    for i, step in enumerate(steps):
        text = str(step) if isinstance(step, str) else json.dumps(step)
        short = text[:120]

        # 1. Vague / conditional language
        for pattern, issue_type in _VAGUE_PATTERNS:
            m = pattern.search(text)
            if m:
                issues.append({
                    "step_index": i,
                    "step_text": short,
                    "issue_type": issue_type,
                    "detail": f"Contains ambiguous phrase: \"{m.group()}\"",
                })

        # 2. Missing quantities — any step that mentions a material/chemical
        #    keyword but has no numeric quantity with units
        material_kws = [
            "add", "mix", "pour", "apply", "deposit", "dissolve", "dilute",
            "dispense", "coat", "spray", "pipette", "weigh", "prepare",
            "solution", "ink", "paste", "resin", "solvent", "monomer",
        ]
        mentions_material = any(kw in text.lower() for kw in material_kws)
        has_quantity = bool(_QUANTITY_PATTERN.search(text))
        if mentions_material and not has_quantity:
            issues.append({
                "step_index": i,
                "step_text": short,
                "issue_type": "missing_quantity",
                "detail": "Step mentions a material/chemical action but has no quantity with units.",
            })

        # 3. Missing temperature or time for thermal steps
        thermal_kws = ["cure", "anneal", "bake", "dry", "sinter", "heat", "oven", "hotplate", "autoclave"]
        is_thermal = any(kw in text.lower() for kw in thermal_kws)
        has_temp = bool(_TEMP_PATTERN.search(text))
        has_time = bool(_TIME_PATTERN.search(text))
        if is_thermal and not has_temp:
            issues.append({
                "step_index": i,
                "step_text": short,
                "issue_type": "missing_temperature",
                "detail": "Thermal step missing target temperature (e.g. 120°C).",
            })
        if is_thermal and not has_time:
            issues.append({
                "step_index": i,
                "step_text": short,
                "issue_type": "missing_duration",
                "detail": "Thermal step missing duration (e.g. 30 min).",
            })

        # 4. Missing equipment — steps that imply specific equipment but don't name it
        equip_action_kws = [
            ("spin", "spin coater"), ("sputter", "sputter coater"),
            ("evaporat", "evaporator"), ("plasma", "plasma cleaner/etcher"),
            ("uv", "UV lamp/source"), ("autoclave", "autoclave"),
            ("centrifug", "centrifuge"), ("sonicati", "sonicator/ultrasonic bath"),
        ]
        for kw, equip_name in equip_action_kws:
            if kw in text.lower() and equip_name.lower() not in text.lower():
                equip_list = fab.get("equipment_needed") or []
                equip_names_lower = " ".join(
                    str(e.get("name", "") if isinstance(e, dict) else e).lower()
                    for e in equip_list
                )
                if kw not in equip_names_lower:
                    issues.append({
                        "step_index": i,
                        "step_text": short,
                        "issue_type": "missing_equipment_ref",
                        "detail": f"Step implies '{kw}' but equipment '{equip_name}' not mentioned in step or equipment_needed list.",
                    })

        # 5. Empty or trivially short step
        stripped = text.strip()
        if len(stripped) < 15:
            issues.append({
                "step_index": i,
                "step_text": short,
                "issue_type": "step_too_short",
                "detail": "Step is too short to be actionable.",
            })

    # 6. Check for logical ordering gaps (outputs referenced before produced)
    all_text_up_to: List[str] = []
    for i, step in enumerate(steps):
        text = str(step) if isinstance(step, str) else json.dumps(step)
        ref_kws = ["from step", "from previous", "prepared above", "resulting", "the mixture", "the solution", "the film"]
        for kw in ref_kws:
            if kw in text.lower() and i == 0:
                issues.append({
                    "step_index": i,
                    "step_text": text[:120],
                    "issue_type": "ordering_gap",
                    "detail": f"First step references a prior result (\"{kw}\") but nothing precedes it.",
                })
        all_text_up_to.append(text)

    return issues


# ── LLM-based followability refinement ──────────────────────────────────


def refine_fabrication_ambiguity(design: Dict[str, Any]) -> Dict[str, Any]:
    """
    Analyzes fabrication steps and clarifies ambiguities like 'if necessary',
    'approximately', or missing parameters.
    """
    fab = design.get("fabrication", {})
    if not fab or not fab.get("process_steps"):
        return design

    system = """You are a fabrication expert. Your goal is to remove ambiguity from fabrication steps for wearable electronics.
Ambiguities include:
- Conditional phrases like "if necessary", "if needed", "possibly".
- Vague measurements like "approximately", "about", "around", "a few minutes".
- Missing specific parameters for curing (temp/time), deposition (speed/pressure), or mixing (ratios).

Your task:
1. Review the provided fabrication steps.
2. Resolve all conditional logic into clear, direct instructions (e.g., instead of "if necessary, anneal", use "Anneal at 120°C for 30 minutes").
3. Replace 'approximate' values with specific, industry-standard targets for the given materials.
4. Ensure the steps form a logical sequence without gaps.

Output ONLY the updated 'fabrication' object as valid JSON. Do not change other parts of the design."""

    user = f"""Current fabrication steps:
{json.dumps(fab, indent=2)}

Design Context:
Application: {design.get('application', {}).get('use_case')}
Materials: {json.dumps(design.get('materials', {}), indent=2)}

Output the refined fabrication JSON only."""

    try:
        content = call_llm([{"role": "system", "content": system}, {"role": "user", "content": user}])
        refined_fab = extract_json(content)
        if refined_fab and "process_steps" in refined_fab:
            design["fabrication"] = refined_fab
    except Exception as e:
        print(f"Fabrication refinement failed: {e}")

    return design


def refine_fabrication_followability(design: Dict[str, Any], max_rounds: int = 2, verbose: bool = True) -> Dict[str, Any]:
    """Two-pass fabrication refinement: structured audit then targeted LLM fix.

    Pass 1 — ``audit_fabrication_steps`` finds concrete, categorised gaps.
    Pass 2 — An LLM call receives *only* the flagged issues and fixes them,
             keeping all non-flagged steps unchanged.

    Runs up to ``max_rounds`` audit→fix cycles (stops early when clean).
    """
    def log(msg: str) -> None:
        if verbose:
            print(msg)

    for round_num in range(max_rounds):
        issues = audit_fabrication_steps(design)
        if not issues:
            log(f"  Fabrication followability: clean (round {round_num + 1}).")
            return design

        log(f"  Fabrication followability: {len(issues)} issues found (round {round_num + 1}).")
        for iss in issues[:8]:
            log(f"    [{iss['issue_type']}] step {iss['step_index']}: {iss['detail']}")

        fab = design.get("fabrication") or {}
        issues_text = json.dumps(issues[:20], indent=2)

        system = """You are a fabrication process editor for wearable electronics. You receive fabrication steps and a list of specific issues found by an automated audit.

Your task — fix ONLY the flagged issues:
1. For "conditional_phrase": replace the conditional with a definitive instruction using standard values.
2. For "vague_quantity": add a specific quantity with units (e.g. "5 g", "10 mL", "200 µL/cm²"). Use industry-standard values for the given materials.
3. For "missing_quantity": add explicit quantities for every material, chemical, or consumable mentioned.
4. For "missing_temperature": add a specific target temperature (e.g. "120°C").
5. For "missing_duration": add a specific time (e.g. "30 min", "2 hours").
6. For "missing_equipment_ref": name the required equipment in the step text or add it to equipment_needed.
7. For "step_too_short": expand the step into a clear, actionable instruction.
8. For "ordering_gap": reorder or add a preparatory step so each step can reference only prior outputs.
9. For "vague_endpoint": replace with a measurable endpoint (e.g. "until resistance < 100 Ω" or "until dry to touch, approximately 15 min at 60°C").

DO NOT remove or rewrite steps that have no flagged issues. Preserve them verbatim.
Every step must be a clear, standalone instruction that a lab technician can follow without asking questions.
Output ONLY the updated 'fabrication' JSON object (process_steps, equipment_needed, etc.). No markdown."""

        user = (
            f"Current fabrication:\n{json.dumps(fab, indent=2)}\n\n"
            f"Design context:\n"
            f"  Application: {design.get('application', {}).get('use_case')}\n"
            f"  Materials: {json.dumps(design.get('materials', {}), indent=2)}\n\n"
            f"Audit issues to fix:\n{issues_text}\n\n"
            "Output the corrected fabrication JSON only."
        )

        try:
            content = call_llm([
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ])
            refined_fab = extract_json(content)
            if refined_fab and "process_steps" in refined_fab:
                design["fabrication"] = refined_fab
        except Exception as e:
            log(f"  Fabrication followability refinement failed: {e}")
            break

    return design
