"""
Wearables scaffold pipeline.

Takes a materials-only design (from the materials agent) and scaffolds the
full wearable device design by adding sensing, hardware, power, and
signal_processing sections.  Optionally appends hardware-integration
fabrication steps and equipment to the existing fabrication plan.

Flow:
  1.  Accept materials design (application + materials + fabrication + citations)
  2.  Run Phase 1b → sensing, hardware, power, signal_processing
  3.  Optionally augment fabrication with hardware-integration steps
  4.  Assemble into full design via Phase 3a
  5.  Validate (Phase 3b) → Refine (Phase 3c) if invalid
"""

import json
from typing import Any, Dict, List, Optional, Tuple

from src.design.design_pipeline import (
    call_llm,
    extract_json,
    run_phase_1a,
    run_phase_1b,
    run_phase_2b,
    run_phase_3a,
    run_phase_3b,
    run_phase_3c,
    MAX_REFINEMENT_ROUNDS,
)


def _build_problem_summary_from_design(design: Dict[str, Any]) -> Dict[str, Any]:
    """Extract a problem summary dict from an existing materials design."""
    app = design.get("application") or {}
    return {
        "use_case": app.get("use_case") or "Wearable monitoring",
        "wear_location": app.get("wear_location") or "wrist",
        "target_wear_time_hours": app.get("target_wear_time_hours") or 24,
        "constraints": [],
        "performance_notes": [],
    }


def _augment_fabrication_for_hardware(
    existing_fabrication: Dict[str, Any],
    component_design: Dict[str, Any],
    materials: Dict[str, Any],
    problem_summary: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Add hardware-integration steps (assembly, soldering, testing) to fabrication.

    Returns (updated_fabrication, new_citations).
    """
    mcu = (component_design.get("hardware") or {}).get("mcu", "MCU")
    wireless = (component_design.get("hardware") or {}).get("wireless", "BLE")
    signals = (component_design.get("sensing") or {}).get("signals", [])
    sensor_parts = [s.get("sensor_part") or s.get("sensor_type") or "sensor" for s in signals]
    substrate = materials.get("substrate", "substrate")

    system = (
        "You are a manufacturing integration expert. You are given an existing set of "
        "fabrication steps that covers the materials/electrode fabrication. You must now "
        "ADD additional steps that integrate the electronic hardware into the device.\n\n"
        "RULES:\n"
        "- Output ONLY the NEW steps to append (not the existing ones).\n"
        "- Each step must include SPECIFIC QUANTITIES with units for every material or "
        "consumable (e.g., '0.5 g solder paste', '2 mL flux', '10 mm² thermal pad').\n"
        "- Include equipment needed for each step.\n"
        "- Steps must cover: component placement, soldering/bonding, interconnect, "
        "encapsulation sealing, electrical testing, and final QC.\n"
        "- If the substrate is NOT a rigid/flex PCB, describe the alternative attachment "
        "method (conductive adhesive, mechanical clip, etc.).\n"
        "Output valid JSON: { \"additional_steps\": [\"step string\", ...], "
        "\"equipment_needed\": [{\"name\": str, \"purpose\": str, \"specifications\": str}] }. "
        "No markdown."
    )

    user = (
        f"Existing substrate: {substrate}\n"
        f"Hardware to integrate: MCU={mcu}, wireless={wireless}, "
        f"sensors={', '.join(sensor_parts)}\n"
        f"Use case: {problem_summary.get('use_case')}\n\n"
        "Output the JSON with additional_steps and equipment_needed."
    )

    try:
        content = call_llm([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ])
        out = extract_json(content)
    except Exception:
        return existing_fabrication, []

    additional_steps = out.get("additional_steps") or []
    if additional_steps and isinstance(additional_steps, list):
        updated = dict(existing_fabrication)
        existing_steps = list(updated.get("process_steps") or [])
        existing_steps.extend([str(s) for s in additional_steps])
        updated["process_steps"] = existing_steps

        equipment = out.get("equipment_needed") or []
        if equipment and isinstance(equipment, list):
            existing_equip = list(updated.get("equipment_needed") or [])
            existing_equip.extend(equipment)
            updated["equipment_needed"] = existing_equip

        return updated, []

    return existing_fabrication, []


def scaffold_from_materials(
    materials_design: Dict[str, Any],
    user_prompt: Optional[str] = None,
    max_refinement_rounds: int = MAX_REFINEMENT_ROUNDS,
    verbose: bool = True,
) -> Dict[str, Any]:
    """
    Take a materials-only design and scaffold it into a full wearable design.

    Args:
        materials_design: A materials-only design dict with at minimum
            application, materials, fabrication sections.
        user_prompt: Optional additional prompt/context from the user
            (e.g. "make it a 24-hour wrist EEG for tremor monitoring").
        max_refinement_rounds: Max Phase 3c iterations.
        verbose: Print progress logs.

    Returns:
        Full design dict (application + sensing + signal_processing +
        hardware + software + power + materials + fabrication + citations + ...).
    """
    def log(msg: str) -> None:
        if verbose:
            print(msg)

    log("Wearables Scaffold — Extracting problem summary from materials design...")
    problem_summary = _build_problem_summary_from_design(materials_design)

    if user_prompt:
        task_spec = (
            f"{problem_summary['use_case']} on {problem_summary['wear_location']}. "
            f"Additional context: {user_prompt}"
        )
        problem_summary = run_phase_1a(task_spec)
        log(f"  Refined: use_case={problem_summary.get('use_case')}, "
            f"wear_location={problem_summary.get('wear_location')}")

    materials = materials_design.get("materials") or {}
    fabrication = materials_design.get("fabrication") or {"process_steps": []}
    existing_citations = list(materials_design.get("citations") or [])

    log("Wearables Scaffold — Phase 1b: Component design (sensing/hardware/power)...")
    component_design, citations_1b = run_phase_1b(problem_summary)
    all_citations = list(existing_citations)
    all_citations.extend(citations_1b)
    allowed_chunk_ids = {c.get("chunk_id") for c in all_citations if c.get("chunk_id")}
    log(f"  MCU={component_design.get('hardware', {}).get('mcu')}, "
        f"signals={len((component_design.get('sensing') or {}).get('signals', []))}")

    log("Wearables Scaffold — Augmenting fabrication with hardware integration...")
    fabrication, aug_cites = _augment_fabrication_for_hardware(
        fabrication, component_design, materials, problem_summary
    )
    all_citations.extend(aug_cites)
    allowed_chunk_ids |= {c.get("chunk_id") for c in aug_cites if c.get("chunk_id")}
    log(f"  Total fabrication steps: {len(fabrication.get('process_steps', []))}")

    log("Wearables Scaffold — Phase 3a: Assemble full design...")
    design = run_phase_3a(
        problem_summary, component_design, materials, fabrication,
        all_citations, allowed_chunk_ids=allowed_chunk_ids,
    )

    # Fabrication followability: audit → refine ambiguities/gaps
    from src.design.fabrication_refinement import refine_fabrication_followability
    log("Wearables Scaffold — Fabrication followability refinement...")
    design = refine_fabrication_followability(design, max_rounds=2, verbose=verbose)

    log("Wearables Scaffold — Phase 3b: Validate...")
    valid, errors = run_phase_3b(design)
    if valid:
        try:
            from src.constraints.design_validators import run_all_design_validators
            design_ok, design_errors = run_all_design_validators(design)
            if not design_ok:
                valid = False
                errors = [
                    {"path": e.get("path", []), "message": e.get("message", ""), "code": e.get("code", "")}
                    for e in design_errors
                ]
        except ImportError:
            pass

    if valid:
        log("  Valid.")
        return design

    log(f"  Invalid: {len(errors)} errors.")
    context_snippet = ""
    for c in all_citations[:5]:
        context_snippet += (c.get("quote") or "") + "\n"

    for round_num in range(max_refinement_rounds):
        log(f"Wearables Scaffold — Phase 3c: Refinement round {round_num + 1}...")
        corrected = run_phase_3c(design, errors, context_snippet)
        if corrected is None:
            log("  Refiner returned no valid JSON.")
            break
        design = corrected
        valid, errors = run_phase_3b(design)
        if valid:
            log("  Valid after refinement.")
            return design
        log(f"  Still invalid: {len(errors)} errors.")

    log("  Returning last design (may be invalid).")
    return design


def validate_wearables_design(design: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
    """Validate a scaffolded wearable design (delegates to Phase 3b + design validators)."""
    valid, errors = run_phase_3b(design)
    if valid:
        try:
            from src.constraints.design_validators import run_all_design_validators
            design_ok, design_errors = run_all_design_validators(design)
            if not design_ok:
                return False, [
                    {"path": e.get("path", []), "message": e.get("message", ""), "code": e.get("code", "")}
                    for e in design_errors
                ]
        except ImportError:
            pass
    return valid, errors
