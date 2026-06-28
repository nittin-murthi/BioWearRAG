# Import standard libraries
import csv
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def export_constraints(report_path: str, csv_path: str, json_path: str) -> None:
    with open(report_path, "r") as f:
        reports = json.load(f)

    rows = []
    for report in reports:
        power = report.get("power", {})
        bandwidth = report.get("bandwidth", {})
        voltage = report.get("voltage", {})

        bandwidth_range = bandwidth.get("range_Hz") or [None, None]
        voltage_range = voltage.get("range_V") or [None, None]

        rows.append(
            {
                "entity": report.get("entity"),
                "power_value_uA": power.get("value_uA"),
                "power_source": power.get("source"),
                "bandwidth_min_Hz": bandwidth_range[0],
                "bandwidth_max_Hz": bandwidth_range[1],
                "bandwidth_source": bandwidth.get("source"),
                "voltage_min_V": voltage_range[0],
                "voltage_max_V": voltage_range[1],
                "voltage_source": voltage.get("source"),
                "overall_pass": report.get("overall_pass"),
            }
        )

    output_dir = Path(csv_path).parent
    output_dir.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "entity",
        "power_value_uA",
        "power_source",
        "bandwidth_min_Hz",
        "bandwidth_max_Hz",
        "bandwidth_source",
        "voltage_min_V",
        "voltage_max_V",
        "voltage_source",
        "overall_pass",
    ]

    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    with open(json_path, "w") as f:
        json.dump(rows, f, indent=2)


if __name__ == "__main__":
    report_path = PROJECT_ROOT / "data" / "facts" / "ecg_constraint_report.json"
    csv_path = PROJECT_ROOT / "data" / "exports" / "ecg_constraints.csv"
    json_path = PROJECT_ROOT / "data" / "exports" / "ecg_constraints.json"

    export_constraints(str(report_path), str(csv_path), str(json_path))

    print("\nExported ECG constraints:\n")
    print(f"CSV: {csv_path}")
    print(f"JSON: {json_path}")
