# Import standard libraries
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def explain_decision(
    constraint_report: dict[str, Any],
    citations: list[str] | None = None,
) -> dict[str, Any]:
    """
    Build a non-authoritative explanation stub for a single component.
    This explanation does not affect pass/fail.
    """
    power = constraint_report.get("power", {})
    bandwidth = constraint_report.get("bandwidth", {})
    voltage = constraint_report.get("voltage", {})

    return {
        "entity": constraint_report.get("entity"),
        "note": "This explanation does not affect pass/fail.",
        "constraints": {
            "power": {
                "value_uA": power.get("value_uA"),
                "limit_uA": power.get("limit_uA"),
                "pass": power.get("pass"),
                "source": power.get("source"),
                "reason": power.get("reason"),
            },
            "bandwidth": {
                "range_Hz": bandwidth.get("range_Hz"),
                "required_Hz": bandwidth.get("required_Hz"),
                "pass": bandwidth.get("pass"),
                "source": bandwidth.get("source"),
                "reason": bandwidth.get("reason"),
            },
            "voltage": {
                "range_V": voltage.get("range_V"),
                "required_V": voltage.get("required_V"),
                "pass": voltage.get("pass"),
                "source": voltage.get("source"),
                "reason": voltage.get("reason"),
            },
        },
        "citations": citations or [],
        "explanatory_context": (
            "Papers and RAG-based context may be cited here to explain "
            "why the constraints are appropriate, but they do not change "
            "any pass/fail decisions."
        ),
    }


def explain_report_file(report_path: str, citations: list[str] | None = None) -> list[dict[str, Any]]:
    with open(report_path, "r") as f:
        reports = json.load(f)

    return [explain_decision(report, citations) for report in reports]


if __name__ == "__main__":
    report_path = PROJECT_ROOT / "data" / "facts" / "ecg_constraint_report.json"
    output_path = PROJECT_ROOT / "data" / "eval" / "explanations.json"

    explanations = explain_report_file(str(report_path))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(explanations, f, indent=2)

    print("\nExplanation Stubs:\n")
    for explanation in explanations:
        print(explanation)
