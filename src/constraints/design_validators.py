"""
Hard design validators: enforce causal consistency, numeric grounding, and feasibility.

These run after schema validation. Failure means the design is not engineering-credible:
- Pipeline coherence (rates, downsample, Nyquist, anti-aliasing)
- Power budget (breakdown required; runtime must be computed, not reverse-engineered)
- BOM–citation consistency (every part cited; no irrelevant citations)
- Fabrication feasibility (solder → interconnect; spray → thickness method)
- Units sanity (mA vs µA, thickness ranges)

Error format: {"path": [...], "message": str, "code": str}
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple


def _normalize_part(s: str) -> str:
    return (s or "").strip().upper().replace("-", "").replace(" ", "").replace("_", "")


def _source_id_matches_part(source_id: str, part: str) -> bool:
    """True if source_id refers to the part (e.g. ti_ads1293 vs ADS1293)."""
    if not part or not source_id:
        return False
    norm_src = _normalize_part(source_id)
    norm_part = _normalize_part(part)
    return norm_part in norm_src or norm_src in norm_part


# ----- 1. Pipeline coherence -----


def validate_pipeline_coherence(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    - Downsample target must differ from input rate (no no-op downsample).
    - Filter high cutoff must be < Nyquist (0.5 * sampling_rate_hz).
    - If there is a downsampling step, there must be anti-aliasing (filter or step) before/beside it.
    """
    errors = []
    sensing = design.get("sensing") or {}
    pipeline = (design.get("signal_processing") or {}).get("pipeline") or []
    rate_hz = sensing.get("sampling_rate_hz")
    if rate_hz is None:
        return errors  # schema will catch missing

    try:
        current_rate = float(rate_hz)
    except (TypeError, ValueError):
        return errors

    nyquist = 0.5 * current_rate
    has_downsample = False
    downsample_target = None
    has_antialias_before_downsample = False
    step_index = 0

    for i, step in enumerate(pipeline):
        step_name = (step.get("step") or "").strip().lower()
        params = step.get("parameters") or {}

        # Track filter: if high_cut_hz or high_cut exists, check vs Nyquist
        high_cut = params.get("high_cut_hz") or params.get("high_cut")
        if high_cut is not None:
            try:
                hc = float(high_cut)
                if hc >= nyquist:
                    errors.append({
                        "path": ["signal_processing", "pipeline", i, "parameters"],
                        "message": f"Filter high cutoff {hc} Hz must be below Nyquist ({nyquist} Hz) at current sampling rate {current_rate} Hz.",
                        "code": "FILTER_ABOVE_NYQUIST",
                    })
            except (TypeError, ValueError):
                pass

        if "downsample" in step_name or "decimate" in step_name:
            has_downsample = True
            downsample_target = params.get("target_rate_hz") or params.get("output_rate_hz") or params.get("rate_hz")
            if downsample_target is not None:
                try:
                    target = float(downsample_target)
                    if abs(target - current_rate) < 1.0:
                        errors.append({
                            "path": ["signal_processing", "pipeline", i],
                            "message": f"Downsample target rate {target} Hz equals input rate {current_rate} Hz (no-op). Remove this step or set a different target.",
                            "code": "DOWNSAMPLE_NOOP",
                        })
                except (TypeError, ValueError):
                    pass
            # Anti-aliasing: any filter step before this counts
            for j in range(i):
                prev = (pipeline[j].get("step") or "").strip().lower()
                if "filter" in prev or "antialias" in prev or "lowpass" in prev:
                    has_antialias_before_downsample = True
                    break
            step_index = i

    if has_downsample and downsample_target is not None and not has_antialias_before_downsample:
        try:
            target = float(downsample_target)
            if target < current_rate - 1.0:  # actual rate change
                errors.append({
                    "path": ["signal_processing", "pipeline"],
                    "message": "Downsampling step present but no anti-aliasing filter (e.g. lowpass) before it. Add a filter with cutoff <= target Nyquist.",
                    "code": "DOWNSAMPLE_WITHOUT_ANTIALIAS",
                })
        except (TypeError, ValueError):
            pass

    return errors


# ----- 2. Power budget (no reverse-engineered current) -----


def validate_power_budget(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    - If power_breakdown is present: computed average must match estimated_average_current_mA within tolerance; runtime must be capacity / computed_current.
    - If power_breakdown is absent: FIX_REQUIRED — current and runtime must be derived from a breakdown (AFE, MCU, radio duty, etc.), not chosen to hit a target runtime.
    """
    errors = []
    power = design.get("power") or {}
    capacity = power.get("battery_capacity_mAh")
    stated_current = power.get("estimated_average_current_mA")
    stated_runtime = power.get("estimated_runtime_hours")
    breakdown = power.get("power_breakdown") or power.get("breakdown")

    if capacity is None or stated_current is None or stated_runtime is None:
        return errors  # schema handles

    try:
        cap = float(capacity)
        cur = float(stated_current)
        run = float(stated_runtime)
    except (TypeError, ValueError):
        return errors

    if cap <= 0 or cur <= 0:
        return errors

    implied_runtime = cap / cur
    # Smoking gun: runtime is exactly (or suspiciously close to) capacity/current with no breakdown
    runtime_match = abs(implied_runtime - run) < 0.1 if run > 0 else False

    if not breakdown or not isinstance(breakdown, list) or len(breakdown) == 0:
        errors.append({
            "path": ["power"],
            "message": (
                "Power has no breakdown (power_breakdown). estimated_average_current_mA and estimated_runtime_hours must be DERIVED from a subsystem breakdown "
                "(AFE current, MCU active/sleep, radio duty cycle, etc.), not chosen to hit a target. "
                "Add power_breakdown: [{subsystem, current_mA, duty_cycle}, ...] and set estimated_average_current_mA = sum(current_mA * duty_cycle), estimated_runtime_hours = capacity_mAh / that."
            ),
            "code": "POWER_BREAKDOWN_REQUIRED",
        })
        if runtime_match:
            errors.append({
                "path": ["power"],
                "message": f"Reverse-engineered current detected: 500 mAh / 20.8 mA ≈ 24 h. Current must come from component breakdown, not from (capacity / target_runtime).",
                "code": "POWER_CURRENT_REVERSE_ENGINEERED",
            })
        return errors

    # Validate breakdown
    computed_avg = 0.0
    for i, row in enumerate(breakdown):
        if not isinstance(row, dict):
            continue
        curr = row.get("current_mA") or row.get("current_ma")
        duty = row.get("duty_cycle")
        if duty is None:
            duty = 1.0
        try:
            c = float(curr) if curr is not None else 0
            d = float(duty) if duty is not None else 1.0
            computed_avg += c * d
        except (TypeError, ValueError):
            pass

    if computed_avg > 0:
        if abs(computed_avg - cur) / max(cur, 1e-6) > 0.15:  # 15% tolerance
            errors.append({
                "path": ["power"],
                "message": f"estimated_average_current_mA ({cur}) does not match power_breakdown sum ({computed_avg:.2f} mA). They must be consistent.",
                "code": "POWER_BREAKDOWN_MISMATCH",
            })
        computed_runtime = cap / computed_avg
        if abs(computed_runtime - run) / max(run, 1e-6) > 0.15:
            errors.append({
                "path": ["power"],
                "message": f"estimated_runtime_hours ({run}) should be battery_capacity_mAh / computed_current = {cap}/{computed_avg:.2f} ≈ {computed_runtime:.1f} h.",
                "code": "POWER_RUNTIME_MISMATCH",
            })

    return errors


# ----- 3. BOM–citation consistency -----


def validate_bom_citations(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    - Every sensor_part and mcu in the design must have at least one citation whose source_id matches that part.
    - Citations whose source_id does not match any design part are irrelevant (e.g. TI C2000 when MCU is CC2652P). Report as pollution.
    """
    errors = []
    citations = design.get("citations") or []
    bom_parts = set()

    for sig in (design.get("sensing") or {}).get("signals") or []:
        if not isinstance(sig, dict):
            continue
        p = (sig.get("sensor_part") or "").strip()
        if p:
            bom_parts.add(_normalize_part(p))
    mcu = (design.get("hardware") or {}).get("mcu") or ""
    if mcu.strip():
        bom_parts.add(_normalize_part(mcu))

    # Optional: battery/PMIC if we had part numbers
    # for now just sensing + mcu

    cited_sources = set()
    for c in citations:
        sid = (c.get("source_id") or "").strip()
        if sid:
            cited_sources.add(_normalize_part(sid))

    # Every BOM part must have a matching citation
    for part_norm in bom_parts:
        if not part_norm:
            continue
        found = any(
            part_norm in cited or cited in part_norm
            for cited in cited_sources
        )
        if not found:
            # Find original part name for message
            part_display = next(
                (sig.get("sensor_part") or "" for sig in (design.get("sensing") or {}).get("signals") or [] if isinstance(sig, dict) and _normalize_part((sig.get("sensor_part") or "")) == part_norm),
                None
            ) or (design.get("hardware") or {}).get("mcu") if _normalize_part((design.get("hardware") or {}).get("mcu") or "") == part_norm else part_norm
            errors.append({
                "path": ["citations"],
                "message": f"BOM part '{part_display}' has no citation with matching source_id. Every selected part must have at least one supporting citation.",
                "code": "BOM_PART_UNCITED",
            })

    # Citations that don't support any BOM part (pollution)
    irrelevant = []
    for c in citations:
        sid = (c.get("source_id") or "").strip()
        norm_sid = _normalize_part(sid)
        if not norm_sid:
            continue
        supports_any = any(
            (part_norm in norm_sid or norm_sid in part_norm)
            for part_norm in bom_parts
        )
        if not supports_any:
            irrelevant.append(sid)
    if irrelevant:
        errors.append({
            "path": ["citations"],
            "message": f"Citations include sources not used in the design (irrelevant): {irrelevant[:5]}{'...' if len(irrelevant) > 5 else ''}. Remove or move to background. Every citation must support a specific BOM part or claim.",
            "code": "CITATION_POLLUTION",
        })

    return errors


# ----- 4. Fabrication feasibility -----


def validate_fabrication_feasibility(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    - If process_steps mention "solder": require substrate_stack or interconnect_plan (or equivalent) so it's clear what is being soldered to what (pads, traces, rigid-flex).
    - If "spray" or "coat" is used: require target thickness and/or method to measure (so it's not handwaved).
    """
    errors = []
    fabrication = design.get("fabrication") or {}
    steps = fabrication.get("process_steps") or []
    steps_text = " ".join(str(s) for s in steps).lower()

    if "solder" in steps_text:
        # Check for explicit stack/plan or enabling detail in steps
        has_stack = (
            bool(fabrication.get("substrate_stack")) or bool(fabrication.get("interconnect_plan"))
            or "interconnect" in steps_text or "pad" in steps_text or "trace" in steps_text or "flex" in steps_text or "pcb" in steps_text or "rigid" in steps_text
        )
        if not has_stack:
            errors.append({
                "path": ["fabrication"],
                "message": (
                    "Process includes soldering but does not specify substrate stack, interconnect, or pad/trace (e.g. flex PCB, rigid-flex, copper traces). "
                    "Soldering on fabric or soft substrate requires explicit interconnect method and strain relief."
                ),
                "code": "FAB_SOLDER_WITHOUT_STACK",
            })

    if "spray" in steps_text or "coat" in steps_text or "conformal" in steps_text:
        has_thickness = "thickness" in steps_text or (design.get("materials") or {}).get("thickness_um") is not None
        has_measure = "measure" in steps_text or "gauge" in steps_text or "inspect" in steps_text or "qc" in steps_text
        if not has_thickness and not has_measure:
            errors.append({
                "path": ["fabrication"],
                "message": "Coating/spray step present but no target thickness or method to measure (e.g. wet film gauge, dry thickness gauge). Specify thickness_um and inspection.",
                "code": "FAB_COAT_WITHOUT_THICKNESS",
            })

    return errors


# ----- 5. Units sanity -----


def validate_units_sanity(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Spot-check: current in mA (not µA mistaken as mA); thickness in µm range; sampling rate in Hz (not kHz mistaken as Hz)."""
    errors = []
    power = design.get("power") or {}
    cur = power.get("estimated_average_current_mA")
    if cur is not None:
        try:
            c = float(cur)
            if 0 < c < 0.1:  # Likely µA entered as mA
                errors.append({
                    "path": ["power", "estimated_average_current_mA"],
                    "message": f"Estimated current {c} mA is very low; confirm unit (µA vs mA).",
                    "code": "UNITS_CURRENT_SUSPICIOUS",
                })
            if c > 500:  # Likely mA entered as something else or sum error
                errors.append({
                    "path": ["power", "estimated_average_current_mA"],
                    "message": f"Estimated current {c} mA is very high for a wearable; confirm value and unit.",
                    "code": "UNITS_CURRENT_SUSPICIOUS",
                })
        except (TypeError, ValueError):
            pass

    sensing = design.get("sensing") or {}
    rate = sensing.get("sampling_rate_hz")
    if rate is not None:
        try:
            r = float(rate)
            if r > 10000:  # Likely scale error (e.g. 25600 instead of 256)
                errors.append({
                    "path": ["sensing", "sampling_rate_hz"],
                    "message": f"Sampling rate {r} Hz is very high for biopotential; check for scale error (e.g. 256 vs 25600).",
                    "code": "UNITS_SAMPLING_RATE_SUSPICIOUS",
                })
        except (TypeError, ValueError):
            pass

    return errors


# ----- 6. Electrode–skin interface (for biopotential) -----


def validate_electrode_skin_interface(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    For ECG/EEG/EMG/biopotential: require electrode_material and electrode_type (hydrogel vs dry).
    Warn if skin_contact_layer is only tape/adhesive with no electrode interface.
    """
    errors = []
    app = design.get("application") or {}
    use_case = (app.get("use_case") or "").upper()
    if "ECG" not in use_case and "EEG" not in use_case and "EMG" not in use_case and "BIOPOTENTIAL" not in use_case:
        return errors

    materials = design.get("materials") or {}
    skin = (materials.get("skin_contact_layer") or "").lower()
    electrode_material = (materials.get("electrode_material") or "").strip()
    electrode_type = (materials.get("electrode_type") or "").strip()

    if not electrode_material:
        errors.append({
            "path": ["materials"],
            "message": (
                "Biopotential design must specify electrode_material (e.g. Ag/AgCl, conductive polymer, carbon, PEDOT). "
                "skin_contact_layer alone (e.g. tape) is not an electrode interface."
            ),
            "code": "ELECTRODE_MATERIAL_MISSING",
        })
    if not electrode_type:
        errors.append({
            "path": ["materials"],
            "message": (
                "Biopotential design must specify electrode_type: hydrogel, dry, or wet. "
                "Required for impedance and motion artifact reasoning."
            ),
            "code": "ELECTRODE_TYPE_MISSING",
        })
    if electrode_material and ("tape" in skin or "adhesive" in skin) and not any(
        x in skin for x in ["agcl", "ag/cl", "conductive", "electrode", "hydrogel", "carbon", "pedot"]
    ):
        errors.append({
            "path": ["materials", "skin_contact_layer"],
            "message": (
                "skin_contact_layer appears to be tape/adhesive only. "
                "Specify how the electrode (electrode_material) interfaces to skin (e.g. hydrogel layer, dry contact)."
            ),
            "code": "ELECTRODE_INTERFACE_VAGUE",
        })
    return errors


# ----- 7. Constraints / failure modes / verification -----


def validate_constraints_and_verification(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Require explicit constraints (or assumptions), failure_modes, and verification so the output is engineering, not story.
    """
    errors = []
    has_constraints = bool(design.get("constraints") and isinstance(design["constraints"], dict))
    has_assumptions = bool(design.get("assumptions") and isinstance(design["assumptions"], list) and len(design["assumptions"]) > 0)
    if not has_constraints and not has_assumptions:
        errors.append({
            "path": [],
            "message": "Design must include constraints (hard limits: max_current_mA, max_thickness_um, min_snr_db, etc.) or assumptions (array of explicit assumptions with risk).",
            "code": "CONSTRAINTS_OR_ASSUMPTIONS_MISSING",
        })
    failure_modes = design.get("failure_modes")
    if not failure_modes or not isinstance(failure_modes, list) or len(failure_modes) == 0:
        errors.append({
            "path": ["failure_modes"],
            "message": "Design must list failure_modes (e.g. motion artifact, sweat ingress, delamination, ESD, lead-off) with mitigation.",
            "code": "FAILURE_MODES_MISSING",
        })
    verification = design.get("verification")
    if not verification or not isinstance(verification, list) or len(verification) == 0:
        errors.append({
            "path": ["verification"],
            "message": "Design must include verification: how constraints and failure modes are tested (what, method).",
            "code": "VERIFICATION_MISSING",
        })
    return errors


# ----- 8. Claims layer (evidence map) -----

KEY_CLAIM_PATHS = [
    "power.estimated_average_current_mA",
    "power.estimated_runtime_hours",
    "sensing.sampling_rate_hz",
]


def validate_claims_layer(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    - If claims exist: each claim must have path and provenance; derived must have calculation, cited must have chunk_id or quote_snippet, assumed must have risk.
    - Require that key numeric claims (power current, runtime, sampling_rate) have a corresponding claim entry. If claims array is missing or empty, error so refiner adds them.
    """
    errors = []
    claims = design.get("claims")
    if not claims or not isinstance(claims, list):
        errors.append({
            "path": ["claims"],
            "message": "Design must include a claims array: each key numeric (power.estimated_average_current_mA, power.estimated_runtime_hours, sensing.sampling_rate_hz) must have path, provenance (derived|cited|assumed), and evidence (calculation, chunk_id/quote_snippet, or risk for assumed).",
            "code": "CLAIMS_MISSING",
        })
        return errors

    paths_found = set()
    for i, c in enumerate(claims):
        if not isinstance(c, dict):
            continue
        path = c.get("path")
        prov = c.get("provenance")
        if not path or not prov:
            errors.append({
                "path": ["claims", i],
                "message": "Each claim must have path and provenance.",
                "code": "CLAIM_INCOMPLETE",
            })
            continue
        paths_found.add(path.strip().lower())
        if prov == "derived" and not c.get("calculation"):
            errors.append({
                "path": ["claims", i],
                "message": f"Claim {path} is derived but has no calculation.",
                "code": "CLAIM_DERIVED_NO_CALCULATION",
            })
        if prov == "cited" and not c.get("chunk_id") and not c.get("quote_snippet"):
            errors.append({
                "path": ["claims", i],
                "message": f"Claim {path} is cited but has no chunk_id or quote_snippet.",
                "code": "CLAIM_CITED_NO_EVIDENCE",
            })
        if prov == "assumed" and not c.get("risk"):
            errors.append({
                "path": ["claims", i],
                "message": f"Claim {path} is assumed but has no risk (high|medium|low).",
                "code": "CLAIM_ASSUMED_NO_RISK",
            })

    for key in KEY_CLAIM_PATHS:
        if key.lower() not in paths_found:
            errors.append({
                "path": ["claims"],
                "message": f"Key claim path missing in claims array: {key}. Add a claim with path, provenance, and evidence.",
                "code": "CLAIM_KEY_PATH_MISSING",
            })
    return errors


# ----- 9. Physics / Feasibility (Hard checks) -----


def validate_physical_feasibility(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Check for physical impossibilities, e.g. 3-lead ECG on a single wrist without external leads.
    """
    errors = []
    app = design.get("application") or {}
    use_case = (app.get("use_case") or "").lower()
    location = (app.get("wear_location") or "").lower()
    
    # ECG Physics
    if "ecg" in use_case or "ekg" in use_case:
        # Check for multi-lead on single point
        sensing = design.get("sensing") or {}
        signals = sensing.get("signals") or []
        # Naive check for "3-lead" or "12-lead" in signals or use_case
        is_multi_lead = "3-lead" in use_case or "12-lead" in use_case or "multi-lead" in use_case
        if not is_multi_lead:
            for s in signals:
                st = (s.get("signal_type") or "").lower()
                desc = (s.get("description") or "").lower()
                if "3-lead" in st or "3-lead" in desc:
                    is_multi_lead = True
                    break
        
        is_single_limb = "wrist" in location or "finger" in location or "arm" in location
        if "chest" in location or "torso" in location or "body" in location:
            is_single_limb = False
            
        if is_multi_lead and is_single_limb:
            # Exception: if design explicitly mentions "other hand" or "finger touch" in assumptions or constraints
            assumptions = " ".join(design.get("assumptions") or []).lower()
            constraints = str(design.get("constraints") or "").lower()
            if "other hand" not in assumptions and "touch" not in assumptions and "other hand" not in constraints:
                errors.append({
                    "path": ["application", "use_case"],
                    "message": (
                        f"Physics violation: '{use_case}' on '{location}' implies multi-lead ECG on a single limb. "
                        "3-lead ECG requires at least 3 electrodes forming a triangle (e.g. RA, LA, LL). "
                        "Single wrist can only do 1-lead (with other hand contact) or PPG. "
                        "Change to '1-lead' or require 'other hand touch'."
                    ),
                    "code": "PHYSICS_IMPOSSIBLE_ECG_LEADS",
                })

    return errors


def validate_fabrication_followability(design: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Check that fabrication steps are concrete enough for a technician to follow.

    Uses the structured audit from fabrication_refinement.  Only *blocking*
    issue types are promoted to hard errors here (the refinement pass should
    have already cleaned up minor ones).
    """
    errors: List[Dict[str, Any]] = []
    try:
        from src.design.fabrication_refinement import audit_fabrication_steps
    except ImportError:
        return errors

    issues = audit_fabrication_steps(design)
    if not issues:
        return errors

    blocking_types = {
        "missing_quantity",
        "missing_temperature",
        "missing_duration",
        "conditional_phrase",
        "vague_quantity",
        "vague_endpoint",
        "step_too_short",
    }
    blocking = [i for i in issues if i["issue_type"] in blocking_types]
    if not blocking:
        return errors

    summary_lines = []
    for iss in blocking[:6]:
        summary_lines.append(
            f"  step {iss['step_index']}: [{iss['issue_type']}] {iss['detail']}"
        )
    if len(blocking) > 6:
        summary_lines.append(f"  ... and {len(blocking) - 6} more")

    errors.append({
        "path": ["fabrication", "process_steps"],
        "message": (
            f"Fabrication has {len(blocking)} followability issue(s) — steps cannot be executed "
            "without follow-up questions. Each step must include specific quantities, "
            "temperatures, durations, and clear instructions.\n"
            + "\n".join(summary_lines)
        ),
        "code": "FAB_NOT_FOLLOWABLE",
    })
    return errors


def run_all_design_validators(design: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
    """
    Run all hard validators. Returns (passed, errors).
    If any validator returns errors, design is not accepted (FIX_REQUIRED).
    """
    errors = []
    errors.extend(validate_pipeline_coherence(design))
    errors.extend(validate_power_budget(design))
    errors.extend(validate_bom_citations(design))
    errors.extend(validate_fabrication_feasibility(design))
    errors.extend(validate_fabrication_followability(design))
    errors.extend(validate_units_sanity(design))
    errors.extend(validate_electrode_skin_interface(design))
    errors.extend(validate_constraints_and_verification(design))
    errors.extend(validate_claims_layer(design))
    errors.extend(validate_physical_feasibility(design))
    return (len(errors) == 0, errors)
