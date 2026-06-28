# Import standard libraries
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


def evaluate_constraints(report_path: str) -> dict:
    with open(report_path, "r") as f:
        reports = json.load(f)

    total = len(reports)
    overall_passes = 0
    power_passes = 0
    bandwidth_passes = 0
    voltage_passes = 0

    for report in reports:
        if report.get("overall_pass"):
            overall_passes += 1
        if report.get("power", {}).get("pass"):
            power_passes += 1
        if report.get("bandwidth", {}).get("pass"):
            bandwidth_passes += 1
        if report.get("voltage", {}).get("pass"):
            voltage_passes += 1

    metrics = {
        "total_components": total,
        "pass_rate": _safe_rate(overall_passes, total),
        "per_constraint_pass_rate": {
            "power": _safe_rate(power_passes, total),
            "bandwidth": _safe_rate(bandwidth_passes, total),
            "voltage": _safe_rate(voltage_passes, total),
        },
    }

    return metrics


if __name__ == "__main__":
    report_path = PROJECT_ROOT / "data" / "facts" / "ecg_constraint_report.json"
    output_path = PROJECT_ROOT / "data" / "eval" / "constraint_metrics.json"

    metrics = evaluate_constraints(str(report_path))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(metrics, f, indent=2)

    print("\nConstraint Evaluation Metrics:\n")
    print(f"Total components: {metrics['total_components']}")
    print(f"Overall pass rate: {metrics['pass_rate']:.3f}")
    print(
        "Per-constraint pass rates: "
        f"power={metrics['per_constraint_pass_rate']['power']:.3f}, "
        f"bandwidth={metrics['per_constraint_pass_rate']['bandwidth']:.3f}, "
        f"voltage={metrics['per_constraint_pass_rate']['voltage']:.3f}"
    )
