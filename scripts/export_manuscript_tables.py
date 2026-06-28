#!/usr/bin/env python3
"""
Export manuscript tables from WearBioRAG design artifacts.

Generates JSON + CSV under manuscript-dir/tables/ for:
  - Table 1:  design case study summary
  - Table 2b: Design A vs. Design B head-to-head
  - Table 2:  fabrication bench metrics (targets + measured from comparison JSON)
  - Table 4:  MIT-BIH DS2 test metrics (static values from test-code-gen-2 notebook)

When to use this script vs. design_ab_comparison.json:
  - design_ab_comparison.json: curated source of truth for A/B differences, when-to-use
    guidance, and bench measured values (edit measured fields there first).
  - This script: regenerates paste-ready table files; do not hand-edit outputs.

Usage (from repo root):
    python scripts/export_manuscript_tables.py
    python scripts/export_manuscript_tables.py --include-design-runs
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
MANUSCRIPT_DIR = REPO_ROOT / "manuscript-dir"
TABLES_DIR = MANUSCRIPT_DIR / "tables"
COMPARISON_JSON = TABLES_DIR / "design_ab_comparison.json"
DESIGN_A_JSON = MANUSCRIPT_DIR / "design_export (3).json"
DESIGN_B_JSON = MANUSCRIPT_DIR / "electrode_design_final.json"
DESIGN_RUNS_DIR = REPO_ROOT / "design_runs"

# Locked DS2 test metrics from test-code-gen-2/main.ipynb (final evaluation cell)
TABLE4_MITBIH_DS2 = [
    {
        "model": "Gradient Boosting",
        "accuracy": 0.9438,
        "f1_arrhythmia": 0.7428,
        "precision_arrhythmia": 0.7459,
        "recall_arrhythmia": 0.7397,
        "roc_auc": 0.9462,
        "pr_auc": 0.8467,
    },
    {
        "model": "Random Forest",
        "accuracy": 0.9548,
        "f1_arrhythmia": 0.8067,
        "precision_arrhythmia": 0.7606,
        "recall_arrhythmia": 0.8588,
        "roc_auc": 0.9555,
        "pr_auc": 0.8781,
    },
    {
        "model": "1D CNN (+ RR)",
        "accuracy": 0.8528,
        "f1_arrhythmia": 0.5668,
        "precision_arrhythmia": 0.4185,
        "recall_arrhythmia": 0.8778,
        "roc_auc": 0.9412,
        "pr_auc": 0.7490,
    },
]


def _load_json(path: Path) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"  wrote {path.relative_to(REPO_ROOT)}")


def _write_csv(path: Path, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    print(f"  wrote {path.relative_to(REPO_ROOT)}")


def _materials_one_liner(design: Dict[str, Any]) -> str:
    m = design.get("materials") or {}
    parts = [
        m.get("electrode_material"),
        m.get("substrate"),
        m.get("encapsulation"),
    ]
    return "; ".join(p for p in parts if p) or "—"


def _summarize_materials_design(
    path: Path,
    design: Dict[str, Any],
    comparison_entry: Optional[Dict[str, Any]],
    role: str,
) -> Dict[str, Any]:
    fab = design.get("fabrication") or {}
    steps = fab.get("process_steps") or []
    citations = design.get("citations") or []
    comp = comparison_entry or {}
    specs = comp.get("key_specs") or {}
    return {
        "case_id": comp.get("id") or path.stem,
        "role": role,
        "source_file": str(path.relative_to(REPO_ROOT)),
        "name": design.get("name", path.stem),
        "use_case": (design.get("application") or {}).get("use_case", "—"),
        "agent_path": comp.get("agent_path", "materials_pipeline"),
        "materials_summary": _materials_one_liner(design),
        "process_step_count": len(steps),
        "citation_count": len(citations),
        "substrate_thickness": specs.get("substrate_thickness_um", "—"),
        "encapsulation_strategy": specs.get("encapsulation", "—"),
        "interconnect": specs.get("interconnect", "—"),
        "manuscript_label": comp.get("manuscript_label", "—"),
        "schema_valid": None,
        "validators_passed": None,
    }


def _summarize_design_run(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = _load_json(path)
    except (json.JSONDecodeError, OSError):
        return None
    design = data.get("design") or data
    validation = data.get("validation") or {}
    meta = data.get("meta") or {}
    fab = design.get("fabrication") or {}
    return {
        "case_id": path.stem,
        "role": "full_pipeline_case_study",
        "source_file": str(path.relative_to(REPO_ROOT)),
        "name": meta.get("label", path.stem),
        "use_case": (design.get("application") or {}).get("use_case", "—"),
        "agent_path": "design_pipeline (full wearables)",
        "materials_summary": _materials_one_liner(design),
        "process_step_count": len(fab.get("process_steps") or []),
        "citation_count": len(design.get("citations") or []),
        "substrate_thickness": "—",
        "encapsulation_strategy": (design.get("materials") or {}).get("encapsulation", "—"),
        "interconnect": fab.get("interconnect_plan", "—")[:80] if fab.get("interconnect_plan") else "—",
        "manuscript_label": meta.get("label", path.stem),
        "schema_valid": validation.get("schema_valid"),
        "validators_passed": validation.get("design_validators_passed"),
    }


def build_table1(include_design_runs: bool) -> List[Dict[str, Any]]:
    comparison = _load_json(COMPARISON_JSON)
    design_a = _load_json(DESIGN_A_JSON)
    design_b = _load_json(DESIGN_B_JSON)

    rows = [
        _summarize_materials_design(
            DESIGN_A_JSON, design_a, comparison.get("design_a"), role="fabrication_build_a"
        ),
        _summarize_materials_design(
            DESIGN_B_JSON, design_b, comparison.get("design_b"), role="fabrication_build_b"
        ),
    ]

    if include_design_runs and DESIGN_RUNS_DIR.is_dir():
        for json_path in sorted(DESIGN_RUNS_DIR.rglob("*.json")):
            if json_path.name.startswith("."):
                continue
            row = _summarize_design_run(json_path)
            if row:
                rows.append(row)

    return rows


def build_table2b(comparison: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for item in comparison.get("head_to_head_differences", []):
        rows.append({
            "dimension": item.get("dimension"),
            "design_a": item.get("design_a"),
            "design_b": item.get("design_b"),
        })
    return rows


def build_table2(comparison: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for m in comparison.get("bench_metrics_template", []):
        rows.append({
            "metric": m.get("display_name"),
            "metric_id": m.get("metric_id"),
            "design_a_target": m.get("design_a_target"),
            "design_b_target": m.get("design_b_target"),
            "measurement_method": m.get("measurement_method"),
            "design_a_measured": m.get("design_a_measured"),
            "design_b_measured": m.get("design_b_measured"),
            "design_a_pass": m.get("design_a_pass"),
            "design_b_pass": m.get("design_b_pass"),
        })
    return rows


def export_all(output_dir: Path, include_design_runs: bool) -> None:
    print(f"Exporting manuscript tables to {output_dir.relative_to(REPO_ROOT)}/")
    comparison = _load_json(COMPARISON_JSON)

    # Table 1
    t1 = build_table1(include_design_runs)
    _write_json(output_dir / "table1_design_cases.json", {"rows": t1})
    _write_csv(
        output_dir / "table1_design_cases.csv",
        t1,
        fieldnames=list(t1[0].keys()) if t1 else [],
    )

    # Table 2b
    t2b = build_table2b(comparison)
    _write_json(output_dir / "table2b_design_ab_head_to_head.json", {"rows": t2b})
    _write_csv(
        output_dir / "table2b_design_ab_head_to_head.csv",
        t2b,
        fieldnames=["dimension", "design_a", "design_b"],
    )

    # Table 2
    t2 = build_table2(comparison)
    _write_json(output_dir / "table2_fabrication_targets.json", {"rows": t2})
    _write_csv(
        output_dir / "table2_fabrication_targets.csv",
        t2,
        fieldnames=[
            "metric",
            "metric_id",
            "design_a_target",
            "design_b_target",
            "measurement_method",
            "design_a_measured",
            "design_b_measured",
            "design_a_pass",
            "design_b_pass",
        ],
    )

    # Table 4
    _write_json(output_dir / "table4_mitbih_ds2.json", {"rows": TABLE4_MITBIH_DS2})
    _write_csv(
        output_dir / "table4_mitbih_ds2.csv",
        TABLE4_MITBIH_DS2,
        fieldnames=[
            "model",
            "accuracy",
            "f1_arrhythmia",
            "precision_arrhythmia",
            "recall_arrhythmia",
            "roc_auc",
            "pr_auc",
        ],
    )

    print("Done.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export WearBioRAG manuscript tables (JSON + CSV)."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=TABLES_DIR,
        help="Output directory (default: manuscript-dir/tables)",
    )
    parser.add_argument(
        "--include-design-runs",
        action="store_true",
        help="Include design_runs/*.json rows in Table 1 (supplementary case studies)",
    )
    args = parser.parse_args()

    for required in (COMPARISON_JSON, DESIGN_A_JSON, DESIGN_B_JSON):
        if not required.exists():
            print(f"ERROR: missing required file: {required}", file=sys.stderr)
            return 1

    export_all(args.output_dir.resolve(), args.include_design_runs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
