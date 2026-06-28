"""
Design critique module — holistic review of materials designs.

Unlike fabrication_refinement.py (which audits individual step clarity),
this module reviews the ENTIRE design for logical contradictions,
ambiguous scope, and issues a human reviewer would catch.

Example issues caught:
  - "Encapsulate the entire electrode" when contact pads must stay exposed
  - Fabrication step that would damage a previously deposited layer
  - Coating instruction with ambiguous scope ("coat the device")
  - Missing exclusion zones for sensing surfaces or connectors

Flow:
  1. Critique pass — LLM acts as senior reviewer, returns structured issues
  2. Fix pass — LLM acts as editor, applies fixes to the design JSON
  Repeats up to max_rounds (stops early when clean).
"""

import json
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm, extract_json


# ── Critique prompt ─────────────────────────────────────────────────────

_CRITIQUE_SYSTEM = """\
You are a senior materials scientist and fabrication process reviewer. You are \
performing a final quality review on a wearable device design before it is \
handed to a lab technician for fabrication.

Your job is to find **logical contradictions, ambiguities, and issues** that \
would confuse a human reader or lead to fabrication errors. Focus on:

1. **Scope ambiguity** — Steps that say "coat/encapsulate/deposit on the \
entire device/electrode" without specifying exclusion zones. Contact pads, \
sensing surfaces, and connector areas usually must NOT be coated.

2. **Contradictions between sections** — e.g., materials section says \
"dry electrode for skin contact" but fabrication says "encapsulate the \
electrode surface", which would block skin contact.

3. **Order-of-operations issues** — A step that would damage or cover a \
previously deposited functional layer (e.g., plasma cleaning after \
depositing a conductive polymer).

4. **Missing critical details** — If the design specifies multiple electrode \
areas or layers, every fabrication step must clarify WHICH area/layer it \
applies to.

5. **Implicit assumptions** — Steps that assume knowledge not stated in the \
design (e.g., "connect to the measurement system" without specifying how).

6. **Physical/chemical incompatibilities** — e.g., using a solvent in a \
later step that would dissolve a material deposited earlier.

For each issue found, output a JSON object with:
  - "section": which part of the design (e.g., "fabrication.process_steps[2]", "materials")
  - "issue": clear description of the problem
  - "severity": "high" | "medium" | "low"
  - "suggested_fix": a concrete suggestion for how to fix it

Output ONLY a JSON object: {"issues": [...]} where issues is the array. \
If the design is clean, output {"issues": []}. No markdown, no explanation."""

_FIX_SYSTEM = """\
You are a materials design editor. You receive a wearable device design JSON \
and a list of issues found by a reviewer. Your job is to fix ONLY the \
flagged issues while preserving everything else verbatim.

Rules:
1. For scope ambiguity: add explicit exclusion zones (e.g., "excluding \
contact pad areas and sensing surfaces").
2. For contradictions: resolve in favor of the design's intended function \
(e.g., if it's a skin-contact electrode, don't encapsulate the skin side).
3. For order issues: reorder steps or add protective measures.
4. For missing details: add the necessary specifics.
5. For implicit assumptions: make them explicit in the relevant step.
6. For incompatibilities: substitute a compatible alternative or add a \
protective barrier step.

DO NOT change parts of the design that have no flagged issues.
Output ONLY the complete corrected design JSON. No markdown, no explanation."""


# ── Public API ──────────────────────────────────────────────────────────


def critique_design(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run critique pass — returns list of issues (may be empty)."""
    user = (
        f"Review the following wearable device design for logical issues, "
        f"contradictions, and ambiguities:\n\n"
        f"{json.dumps(design, indent=2)}"
    )
    try:
        content = call_llm([
            {"role": "system", "content": _CRITIQUE_SYSTEM},
            {"role": "user", "content": user},
        ])
        result = extract_json(content)
        issues = result.get("issues", [])
        if isinstance(issues, list):
            return issues
    except Exception as e:
        print(f"  Design critique LLM call failed: {e}")
    return []


def fix_design_issues(
    design: Dict[str, Any],
    issues: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Run fix pass — returns corrected design or None on failure."""
    user = (
        f"Current design:\n{json.dumps(design, indent=2)}\n\n"
        f"Issues to fix:\n{json.dumps(issues, indent=2)}\n\n"
        f"Output the corrected full design JSON only."
    )
    try:
        content = call_llm([
            {"role": "system", "content": _FIX_SYSTEM},
            {"role": "user", "content": user},
        ])
        corrected = extract_json(content)
        if isinstance(corrected, dict):
            # Preserve only the sections that belong in a materials-only design
            # If the original had no hardware sections, strip them from the fix
            has_hardware = "sensing" in design or "hardware" in design
            if not has_hardware:
                for key in ("sensing", "signal_processing", "hardware",
                            "power", "software", "claims", "constraints",
                            "assumptions", "failure_modes", "verification"):
                    corrected.pop(key, None)
            return corrected
    except Exception as e:
        print(f"  Design fix LLM call failed: {e}")
    return None


def critique_and_refine_design(
    design: Dict[str, Any],
    max_rounds: int = 2,
    verbose: bool = True,
) -> Dict[str, Any]:
    """Run critique → fix loop on the entire design.

    Args:
        design: The full design dict to critique.
        max_rounds: Maximum number of critique→fix cycles (default 2).
        verbose: Print progress to stdout.

    Returns:
        The (possibly improved) design dict.
    """
    def log(msg: str) -> None:
        if verbose:
            print(msg)

    for round_num in range(max_rounds):
        log(f"  Design critique — round {round_num + 1}...")
        issues = critique_design(design)

        if not issues:
            log(f"  Design critique: clean (round {round_num + 1}).")
            return design

        # Log found issues
        high = sum(1 for i in issues if i.get("severity") == "high")
        medium = sum(1 for i in issues if i.get("severity") == "medium")
        low = sum(1 for i in issues if i.get("severity") == "low")
        log(f"  Design critique: {len(issues)} issues found "
            f"(high={high}, medium={medium}, low={low}).")
        for iss in issues[:5]:
            log(f"    [{iss.get('severity', '?')}] {iss.get('section', '?')}: "
                f"{iss.get('issue', '?')}")

        # Fix pass
        log(f"  Design critique — applying fixes...")
        corrected = fix_design_issues(design, issues)
        if corrected is None:
            log(f"  Design critique: fix pass returned no valid JSON, "
                f"keeping current design.")
            break
        design = corrected

    log(f"  Design critique: complete.")
    return design
