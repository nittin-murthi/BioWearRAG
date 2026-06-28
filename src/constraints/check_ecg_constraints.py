"""
Authoritative constraints are derived from datasheet-extracted facts and
deterministic rules. Papers and RAG are explanatory only and must never
affect pass/fail outcomes.
"""

# Import standard libraries
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.normalize.normalize_facts import (
    POWER_MAX_UA,
    BW_MIN_HZ,
    BW_MAX_HZ,
    VOLTAGE_MIN_V,
    VOLTAGE_MAX_V,
)


def _extract_value_and_source(field):
    if isinstance(field, dict):
        return field.get("value"), field.get("source")
    return field, None


def _check_power(power_field):
    value, source = _extract_value_and_source(power_field)
    if value is None:
        return {
            "value_uA": None,
            "limit_uA": POWER_MAX_UA,
            "pass": False,
            "source": source,
            "reason": "Missing power value",
        }
    passed = value <= POWER_MAX_UA
    return {
        "value_uA": value,
        "limit_uA": POWER_MAX_UA,
        "pass": passed,
        "source": source,
        "reason": (
            "Max ECG-mode current within low-power wearable limit"
            if passed
            else "Max ECG-mode current exceeds low-power wearable limit"
        ),
    }


def _check_bandwidth(bandwidth_field):
    value, source = _extract_value_and_source(bandwidth_field)
    if value is None:
        return {
            "range_Hz": None,
            "required_Hz": [BW_MIN_HZ, BW_MAX_HZ],
            "pass": False,
            "source": source,
            "reason": "Missing bandwidth value",
        }
    bw_min, bw_max = value
    passed = BW_MIN_HZ <= bw_min and bw_max <= BW_MAX_HZ
    return {
        "range_Hz": [bw_min, bw_max],
        "required_Hz": [BW_MIN_HZ, BW_MAX_HZ],
        "pass": passed,
        "source": source,
        "reason": (
            "ECG bandwidth within required range"
            if passed
            else "ECG bandwidth outside required range"
        ),
    }


def _check_voltage(voltage_field):
    value, source = _extract_value_and_source(voltage_field)
    if value is None:
        return {
            "range_V": None,
            "required_V": [VOLTAGE_MIN_V, VOLTAGE_MAX_V],
            "pass": False,
            "reason": "Missing supply voltage range",
            "source": source,
        }
    v_min, v_max = value
    passed = VOLTAGE_MIN_V <= v_min and v_max <= VOLTAGE_MAX_V
    return {
        "range_V": [v_min, v_max],
        "required_V": [VOLTAGE_MIN_V, VOLTAGE_MAX_V],
        "pass": passed,
        "reason": (
            "Supply voltage range within required range"
            if passed
            else "Supply voltage range outside required range"
        ),
        "source": source,
    }


def check_constraints(normalized_facts_path: str) -> list[dict]:
    with open(normalized_facts_path, "r") as f:
        summaries = json.load(f)

    reports = []
    for summary in summaries:
        power = _check_power(summary.get("power_max_uA"))
        bandwidth = _check_bandwidth(summary.get("bandwidth_range_Hz"))
        voltage = _check_voltage(summary.get("supply_voltage_range_V"))
        overall_pass = power["pass"] and bandwidth["pass"] and voltage["pass"]

        reports.append(
            {
                "entity": summary.get("entity"),
                "power": power,
                "bandwidth": bandwidth,
                "voltage": voltage,
                "overall_pass": overall_pass,
            }
        )

    return reports


if __name__ == "__main__":
    input_path = PROJECT_ROOT / "data" / "facts" / "normalized_facts.json"
    output_path = PROJECT_ROOT / "data" / "facts" / "ecg_constraint_report.json"

    reports = check_constraints(str(input_path))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(reports, f, indent=2)

    print("\nECG Constraint Reports:\n")
    for report in reports:
        print(report)
