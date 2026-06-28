"""
Materials-only design pipeline.

A slimmed-down pipeline that focuses exclusively on materials selection and
fabrication processes. Skips component/hardware/power design entirely.

Phases:
  1a  — Parse task spec (reused from design_pipeline)
  2a  — Materials selection (reused)
  2b  — Fabrication process (reused)
  3a' — Materials-only assembly (no hardware/power/sensing)
  3b  — Validation (materials-mode relaxed)
  3c  — Refinement (materials-only)
"""

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.design.design_pipeline import (
    call_llm,
    extract_json,
    run_phase_1a,
    run_phase_2a,
    run_phase_2b,
    MAX_REFINEMENT_ROUNDS,
)
from src.design.fabrication_refinement import refine_fabrication_ambiguity, refine_fabrication_followability
from src.design.design_critique import critique_and_refine_design


# ---------- Materials-only assembler ----------


def _assemble_materials_design(
    problem_summary: Dict[str, Any],
    materials: Dict[str, Any],
    fabrication: Dict[str, Any],
    all_citations: List[Dict[str, str]],
) -> Dict[str, Any]:
    """Merge materials and fabrication into a materials-only design JSON."""
    def safe_float(v, default: float) -> float:
        if v is None:
            return default
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    application = {
        "use_case": problem_summary.get("use_case") or "Wearable monitoring",
        "wear_location": problem_summary.get("wear_location") or "wrist",
        "target_wear_time_hours": safe_float(
            problem_summary.get("target_wear_time_hours"), 24
        ),
    }

    # Deduplicate citations by chunk_id
    seen = set()
    citations = []
    for c in all_citations:
        cid = c.get("chunk_id") or ""
        if not cid or cid in seen:
            continue
        seen.add(cid)
        citations.append({
            "source_id": c.get("source_id", ""),
            "chunk_id": cid,
            "quote": c.get("quote", "")[:500],
        })

    return {
        "name": f"{application['use_case']} Materials Design",
        "application": application,
        "materials": materials,
        "fabrication": fabrication,
        "citations": citations,
    }


# ---------- Materials-only validator ----------


def validate_materials_design(design: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
    """Validate a materials-only design (relaxed — no hardware/power required)."""
    errors = []
    if "application" not in design or not design["application"]:
        errors.append({"path": ["application"], "message": "Missing application section"})
    if "materials" not in design or not design["materials"]:
        errors.append({"path": ["materials"], "message": "Missing materials section"})
    if "fabrication" not in design or not design["fabrication"]:
        errors.append({"path": ["fabrication"], "message": "Missing fabrication section"})

    mat = design.get("materials") or {}
    if not mat.get("substrate"):
        errors.append({"path": ["materials", "substrate"], "message": "Missing substrate"})
    if not mat.get("encapsulation"):
        errors.append({"path": ["materials", "encapsulation"], "message": "Missing encapsulation"})

    fab = design.get("fabrication") or {}
    steps = fab.get("process_steps") or []
    if not steps:
        errors.append({"path": ["fabrication", "process_steps"], "message": "No fabrication steps"})

    return (len(errors) == 0), errors


# ---------- Materials-only refiner ----------


def _refine_materials_design(
    design: Dict[str, Any],
    errors: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Propose minimal fixes for a materials-only design."""
    system = """You are a materials science editor. Fix the validation errors in this materials-only design.
The design should contain: application, materials (substrate, encapsulation, electrode_material, etc.), fabrication (process_steps), and citations.
There should be NO hardware, sensing, power, or signal_processing sections.
Output only valid JSON with: application, materials, fabrication, citations. No markdown."""

    user = (
        f"Current design:\n{json.dumps(design, indent=2)}\n\n"
        f"Validation errors:\n{json.dumps(errors, indent=2)}\n\n"
        "Output the corrected full design JSON only."
    )

    content = call_llm([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
    try:
        corrected = extract_json(content)
        if isinstance(corrected, dict) and "materials" in corrected:
            # STRIP ALL HARDWARE SECTIONS - Materials agent is strictly materials only
            for key in ("sensing", "signal_processing", "hardware", "power", "software", "claims", "constraints", "assumptions", "failure_modes", "verification"):
                # We only keep application, materials, fabrication, and citations in a materials-only design
                if key not in ("application", "materials", "fabrication", "citations"):
                    corrected.pop(key, None)
            return corrected
    except Exception:
        pass
    return None


# ---------- Modify existing design (materials only) ----------


def modify_materials_in_design(
    existing_design: Dict[str, Any],
    modification_prompt: str,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """
    Given a full or materials-only design and a modification prompt,
    regenerate only the materials and fabrication sections while preserving
    everything else.
    """
    # Extract problem summary from existing design
    app = existing_design.get("application") or {}
    problem_summary = {
        "use_case": app.get("use_case") or "Wearable monitoring",
        "wear_location": app.get("wear_location") or "wrist",
        "target_wear_time_hours": app.get("target_wear_time_hours") or 24,
        "constraints": [],
        "performance_notes": [],
    }

    # Preserve existing constraints and performance notes
    existing_constraints = existing_design.get("constraints_list") or existing_design.get("constraints", {}).get("notes", [])
    if isinstance(existing_constraints, str):
        existing_constraints = [existing_constraints]
    
    # Add modification context to let the LLM know the user's request
    task_spec = (
        f"Base application: {problem_summary['use_case']} on {problem_summary['wear_location']}. "
        f"Existing constraints to maintain: {existing_constraints}. "
        f"Modification request: {modification_prompt}"
    )
    problem_summary = run_phase_1a(task_spec, chat_history=chat_history)

    # Minimal component stub for phase 2a/2b signatures
    component_stub = existing_design.get("hardware") or {}
    component_design = {
        "hardware": component_stub if component_stub else {"mcu": "N/A", "wireless": "N/A"},
        "sensing": existing_design.get("sensing") or {},
    }

    materials, citations_2a = run_phase_2a(component_design, problem_summary)
    fabrication, citations_2b = run_phase_2b(component_design, materials, problem_summary)

    # Merge back into the existing design
    updated = dict(existing_design)
    updated["application"] = {
        "use_case": problem_summary.get("use_case", ""),
        "wear_location": problem_summary.get("wear_location", ""),
        "target_wear_time_hours": problem_summary.get("target_wear_time_hours", 24)
    }
    updated["name"] = f"{updated['application']['use_case']} Materials Design"
    updated["materials"] = materials
    updated["fabrication"] = fabrication

    # Fabrication followability: structured audit → targeted LLM fix
    updated = refine_fabrication_followability(updated, max_rounds=2, verbose=True)

    # Merge citations
    all_citations = list(existing_design.get("citations") or [])
    all_citations.extend(citations_2a)
    all_citations.extend(citations_2b)
    seen = set()
    deduped = []
    for c in all_citations:
        cid = c.get("chunk_id") or ""
        if not cid or cid in seen:
            continue
        seen.add(cid)
        deduped.append(c)
    updated["citations"] = deduped

    # Design critique: holistic review for contradictions and ambiguities
    print("Materials Pipeline — Design critique...")
    updated = critique_and_refine_design(updated, max_rounds=2, verbose=True)

    return updated


# ---------- Main pipeline ----------


def run_materials_pipeline(
    task_spec: str,
    max_refinement_rounds: int = MAX_REFINEMENT_ROUNDS,
    verbose: bool = True,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """
    Run materials-only pipeline: 1a → 2a → 2b → assemble → validate → refine.
    Returns a materials-only design dict.
    """
    def log(msg: str) -> None:
        if verbose:
            print(msg)

    log("Materials Pipeline — Phase 1a: Parse requirements...")
    problem_summary = run_phase_1a(task_spec, chat_history=chat_history)
    log(f"  use_case={problem_summary.get('use_case')}, "
        f"wear_location={problem_summary.get('wear_location')}")

    # Minimal component stub required by phase 2a/2b function signatures
    component_stub = {
        "hardware": {"mcu": "N/A", "wireless": "N/A"},
        "sensing": {"signals": [], "sampling_rate_hz": 0},
    }

    log("Materials Pipeline — Phase 2a: Materials selection...")
    materials, citations_2a = run_phase_2a(component_stub, problem_summary)
    all_citations = list(citations_2a)
    log(f"  substrate={materials.get('substrate')}, "
        f"electrode={materials.get('electrode_material')}")

    log("Materials Pipeline — Phase 2b: Fabrication process...")
    fabrication, citations_2b = run_phase_2b(component_stub, materials, problem_summary)
    all_citations.extend(citations_2b)
    log(f"  steps={len(fabrication.get('process_steps', []))}")

    log("Materials Pipeline — Assembly...")
    design = _assemble_materials_design(
        problem_summary, materials, fabrication, all_citations
    )

    log("Materials Pipeline — Validation...")
    valid, errors = validate_materials_design(design)
    if valid:
        log("  Valid.")
        return design

    log(f"  Invalid: {len(errors)} errors.")

    for round_num in range(max_refinement_rounds):
        log(f"Materials Pipeline — Refinement round {round_num + 1}...")
        corrected = _refine_materials_design(design, errors)
        if corrected is None:
            log("  Refiner returned no valid JSON.")
            break
        design = corrected
        valid, errors = validate_materials_design(design)
        if valid:
            log("  Valid after refinement.")
            return design
        log(f"  Still invalid: {len(errors)} errors.")

    # Fabrication followability: structured audit → targeted LLM fix
    design = refine_fabrication_followability(design, max_rounds=2, verbose=verbose)

    # Design critique: holistic review for contradictions and ambiguities
    log("Materials Pipeline — Design critique...")
    design = critique_and_refine_design(design, max_rounds=2, verbose=verbose)

    log("  Returning final materials design.")
    return design
