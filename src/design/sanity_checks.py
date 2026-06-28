"""
Sanity checks for wearable design output: sampling rate, runtime vs target,
power consistency, and citation grounding (parts must appear in cited sources).
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple


# Reasonable ranges for biopotential (ECG/EEG/EMG) in Hz
BIOPOTENTIAL_SAMPLING_MIN_HZ = 100
BIOPOTENTIAL_SAMPLING_MAX_HZ = 2000

# If sampling rate is above this, likely a scale error (e.g. 25600 instead of 256)
BIOPOTENTIAL_SAMPLING_SUSPICIOUS_HIGH_HZ = 5000


def check_sampling_rate(sensing: Dict[str, Any], use_case: str) -> List[str]:
    """Warn if biopotential design has sampling rate outside normal range or likely wrong scale."""
    issues = []
    use_lower = (use_case or "").upper()
    if "ECG" not in use_lower and "EEG" not in use_lower and "EMG" not in use_lower and "BIOPOTENTIAL" not in use_lower:
        return issues
    rate = sensing.get("sampling_rate_hz")
    if rate is None:
        return issues
    try:
        r = float(rate)
    except (TypeError, ValueError):
        return issues
    if r > BIOPOTENTIAL_SAMPLING_SUSPICIOUS_HIGH_HZ:
        issues.append(
            f"Sampling rate {r} Hz is very high for {use_case}; typical ECG/EEG is 250–500 Hz. "
            "Check for unit/scale error (e.g. 25600 vs 256)."
        )
    elif r < BIOPOTENTIAL_SAMPLING_MIN_HZ:
        issues.append(
            f"Sampling rate {r} Hz is below typical minimum {BIOPOTENTIAL_SAMPLING_MIN_HZ} Hz for biopotential signals."
        )
    elif r > BIOPOTENTIAL_SAMPLING_MAX_HZ:
        issues.append(
            f"Sampling rate {r} Hz is above typical maximum {BIOPOTENTIAL_SAMPLING_MAX_HZ} Hz for biopotential."
        )
    return issues


def check_runtime_vs_target(
    power: Dict[str, Any],
    application: Dict[str, Any],
) -> List[str]:
    """Warn if estimated runtime is below target wear time."""
    issues = []
    target = application.get("target_wear_time_hours")
    runtime = power.get("estimated_runtime_hours")
    if target is None or runtime is None:
        return issues
    try:
        t = float(target)
        r = float(runtime)
    except (TypeError, ValueError):
        return issues
    if r < t * 0.9:  # Allow 10% margin
        issues.append(
            f"Estimated runtime {r} h is below target wear time {t} h. Consider higher capacity or lower current."
        )
    return issues


def check_power_math(power: Dict[str, Any]) -> List[str]:
    """Warn if capacity/current doesn't roughly match stated runtime (capacity_mAh / current_mA ≈ runtime_hours)."""
    issues = []
    cap = power.get("battery_capacity_mAh")
    cur = power.get("estimated_average_current_mA")
    runtime = power.get("estimated_runtime_hours")
    if None in (cap, cur, runtime) or cur <= 0:
        return issues
    try:
        c = float(cap)
        i = float(cur)
        r = float(runtime)
    except (TypeError, ValueError):
        return issues
    implied_hours = c / i
    if r > 0 and abs(implied_hours - r) / r > 0.25:  # More than 25% off
        issues.append(
            f"Power consistency: battery {c} mAh / {i} mA implies ~{implied_hours:.1f} h runtime, "
            f"but design states {r} h. Align estimated_runtime_hours with capacity and current."
        )
    return issues


def _normalize_part_for_match(part: str) -> str:
    """Normalize part number for substring match (e.g. ADS1293, TMS320F28379D)."""
    if not part:
        return ""
    return (part or "").strip().upper().replace("-", "").replace(" ", "")


def _citation_text_for_match(citations: List[Dict[str, Any]]) -> str:
    """
    Build searchable text from both quote and source_id so we catch parts that
    appear in the source (e.g. ti_ads1293) even when the quote excerpt doesn't
    repeat the part number (e.g. diagram caption with "CH1-ECG" only).
    """
    parts = []
    for c in citations:
        parts.append((c.get("quote") or ""))
        parts.append((c.get("source_id") or ""))
    return " ".join(parts).upper().replace("-", "").replace(" ", "")


def check_parts_in_citations(
    design: Dict[str, Any],
    citations: List[Dict[str, Any]],
) -> List[str]:
    """
    Warn if key parts (sensor_part, mcu) do not appear in any citation quote or source_id.
    Checks both so parts grounded in source_id (e.g. ti_ads1293) count as cited even
    when the stored quote excerpt doesn't contain the part number.
    """
    issues = []
    searchable = _citation_text_for_match(citations)
    if not searchable:
        return issues

    # Sensing: sensor_part
    for sig in (design.get("sensing") or {}).get("signals") or []:
        if not isinstance(sig, dict):
            continue
        part = (sig.get("sensor_part") or "").strip()
        if not part:
            continue
        norm = _normalize_part_for_match(part)
        if norm and norm not in searchable:
            issues.append(
                f"Part '{part}' (sensing) is not found in any citation quote or source_id. Ensure it comes from provided sources."
            )

    # Hardware: mcu
    mcu = (design.get("hardware") or {}).get("mcu") or ""
    if mcu and mcu.strip():
        norm = _normalize_part_for_match(mcu)
        if norm and norm not in searchable:
            issues.append(
                f"MCU '{mcu}' is not found in any citation quote or source_id. Ensure it comes from provided sources."
            )

    return issues


def run_sanity_checks(design: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """
    Run all sanity checks on a design dict.
    Returns (warnings, errors). Warnings are non-blocking; errors can be used to force refinement.
    """
    warnings: List[str] = []
    errors: List[str] = []  # Reserved for strict failures if we add them

    app = design.get("application") or {}
    sensing = design.get("sensing") or {}
    power = design.get("power") or {}
    citations = design.get("citations") or []

    warnings.extend(check_sampling_rate(sensing, app.get("use_case") or ""))
    warnings.extend(check_runtime_vs_target(power, app))
    warnings.extend(check_power_math(power))
    warnings.extend(check_parts_in_citations(design, citations))

    return warnings, errors
