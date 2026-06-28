# Import standard libraries
import csv
import json
import sys
from pathlib import Path
from typing import List, Dict, Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

REPORT_PATH = PROJECT_ROOT / "data" / "facts" / "ecg_constraint_report.json"
OUTPUT_JSON = PROJECT_ROOT / "data" / "eval" / "constraint_aggregate_metrics.json"
OUTPUT_CSV = PROJECT_ROOT / "data" / "eval" / "constraint_per_component_metrics.csv"


def _agg_numeric(values: List[float]) -> Dict[str, Any]:
    values = [v for v in values if isinstance(v, (int, float))]
    if not values:
        return {"mean": None, "min": None, "max": None, "count": 0}
    return {
        "mean": sum(values) / len(values),
        "min": min(values),
        "max": max(values),
        "count": len(values),
    }


def aggregate_metrics(reports: List[dict]) -> Dict[str, Any]:
    per_component = []
    for r in reports:
        per_component.append(
            {
                "entity": r.get("entity"),
                "overall_pass": r.get("overall_pass"),
                "power_pass": r.get("power", {}).get("pass"),
                "bandwidth_pass": r.get("bandwidth", {}).get("pass"),
                "voltage_pass": r.get("voltage", {}).get("pass"),
                "power_value_uA": r.get("power", {}).get("value_uA"),
                "bandwidth_min_Hz": (r.get("bandwidth", {}).get("range_Hz") or [None, None])[0],
                "bandwidth_max_Hz": (r.get("bandwidth", {}).get("range_Hz") or [None, None])[1],
                "voltage_min_V": (r.get("voltage", {}).get("range_V") or [None, None])[0],
                "voltage_max_V": (r.get("voltage", {}).get("range_V") or [None, None])[1],
            }
        )

    total = len(per_component)
    aggregate = {
        "total_components": total,
        "overall_pass_rate": sum(1 for r in per_component if r["overall_pass"]) / total if total else 0.0,
        "power_pass_rate": sum(1 for r in per_component if r["power_pass"]) / total if total else 0.0,
        "bandwidth_pass_rate": sum(1 for r in per_component if r["bandwidth_pass"]) / total if total else 0.0,
        "voltage_pass_rate": sum(1 for r in per_component if r["voltage_pass"]) / total if total else 0.0,
        "power_value_uA": _agg_numeric([r["power_value_uA"] for r in per_component]),
        "bandwidth_min_Hz": _agg_numeric([r["bandwidth_min_Hz"] for r in per_component]),
        "bandwidth_max_Hz": _agg_numeric([r["bandwidth_max_Hz"] for r in per_component]),
        "voltage_min_V": _agg_numeric([r["voltage_min_V"] for r in per_component]),
        "voltage_max_V": _agg_numeric([r["voltage_max_V"] for r in per_component]),
    }

    return {"aggregate": aggregate, "per_component": per_component}


if __name__ == "__main__":
    if not REPORT_PATH.exists():
        print(f"Missing constraint report: {REPORT_PATH}")
        sys.exit(1)

    with open(REPORT_PATH, "r") as f:
        reports = json.load(f)

    results = aggregate_metrics(reports)

    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_JSON, "w") as f:
        json.dump(results["aggregate"], f, indent=2)

    with open(OUTPUT_CSV, "w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=list(results["per_component"][0].keys()) if results["per_component"] else [],
        )
        if results["per_component"]:
            writer.writeheader()
            for row in results["per_component"]:
                writer.writerow(row)

    print("\nConstraint aggregate metrics written:\n")
    print(OUTPUT_JSON)
    print(OUTPUT_CSV)
