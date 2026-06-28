# Import standard libraries
import csv
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

EXPLANATIONS_PATH = PROJECT_ROOT / "data" / "eval" / "rag_explanations.json"
OUTPUT_JSON = PROJECT_ROOT / "data" / "eval" / "rag_explanation_metrics.json"
OUTPUT_CSV = PROJECT_ROOT / "data" / "eval" / "rag_explanation_metrics.csv"

MOTION_MIN_CITATIONS = 2


def _extract_numbers(text: str) -> List[str]:
    numbers = re.findall(r"[-+]?\d*\.?\d+", text)
    normalized = []
    for num in numbers:
        if num in {"", ".", "+", "-"}:
            continue
        normalized.append(num.lstrip("+"))
    return normalized


def _collect_allowed_numbers(explanation: dict) -> set[str]:
    allowed = set()

    decision = explanation.get("decision_summary", {})
    for section in ("power", "bandwidth", "voltage"):
        values = decision.get(section, {})
        allowed.update(_extract_numbers(json.dumps(values)))

    for section in ("literature_support", "motion_artifacts"):
        for bullet in explanation.get(section, []):
            allowed.update(_extract_numbers(bullet.get("text", "")))

    return allowed


def _numbers_ok(explanation: dict) -> bool:
    allowed = _collect_allowed_numbers(explanation)
    to_check = []
    to_check.append(json.dumps(explanation.get("decision_summary", {})))
    for section in ("literature_support", "motion_artifacts"):
        for bullet in explanation.get(section, []):
            to_check.append(bullet.get("text", ""))
    to_check.append(explanation.get("note", ""))

    for block in to_check:
        for num in _extract_numbers(block):
            if num not in allowed:
                return False
    return True


def evaluate(explanations: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows = []
    citation_coverage_values = []
    source_diversity_values = []
    no_hallucinated_values = []
    motion_citation_values = []

    for explanation in explanations:
        bullets = explanation.get("literature_support", []) + explanation.get("motion_artifacts", [])
        if bullets:
            covered = sum(1 for b in bullets if b.get("citations"))
            citation_coverage = covered / len(bullets)
        else:
            citation_coverage = 0.0

        paper_ids = set()
        for citation in explanation.get("citations", []):
            paper_id = citation.get("paper_id")
            if paper_id:
                paper_ids.add(paper_id)
        source_diversity = len(paper_ids)

        no_hallucinated_numbers = _numbers_ok(explanation)

        motion_citations = 0
        for bullet in explanation.get("motion_artifacts", []):
            motion_citations += len(bullet.get("citations", []))
        motion_ok = motion_citations >= MOTION_MIN_CITATIONS

        citation_coverage_values.append(citation_coverage)
        source_diversity_values.append(source_diversity)
        no_hallucinated_values.append(no_hallucinated_numbers)
        motion_citation_values.append(motion_ok)

        rows.append(
            {
                "entity": explanation.get("entity"),
                "citation_coverage": citation_coverage,
                "source_diversity": source_diversity,
                "no_hallucinated_numbers": no_hallucinated_numbers,
                "motion_artifact_citations_ok": motion_ok,
            }
        )

    total = len(rows)
    def _min_max(values: List[float]) -> Dict[str, float]:
        if not values:
            return {"min": 0.0, "max": 0.0}
        return {"min": min(values), "max": max(values)}

    metrics = {
        "total_entities": total,
        "citation_coverage_avg": sum(citation_coverage_values) / total if total else 0.0,
        "source_diversity_avg": sum(source_diversity_values) / total if total else 0.0,
        "no_hallucinated_numbers_rate": sum(1 for v in no_hallucinated_values if v) / total if total else 0.0,
        "motion_artifact_citations_rate": sum(1 for v in motion_citation_values if v) / total if total else 0.0,
        "citation_coverage_minmax": _min_max(citation_coverage_values),
        "source_diversity_minmax": _min_max(source_diversity_values),
    }

    return {"metrics": metrics, "rows": rows}


if __name__ == "__main__":
    if not EXPLANATIONS_PATH.exists():
        print(f"Missing explanations file: {EXPLANATIONS_PATH}")
        sys.exit(1)

    with open(EXPLANATIONS_PATH, "r") as f:
        explanations = json.load(f)

    results = evaluate(explanations)

    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_JSON, "w") as f:
        json.dump(results["metrics"], f, indent=2)

    with open(OUTPUT_CSV, "w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "entity",
                "citation_coverage",
                "source_diversity",
                "no_hallucinated_numbers",
                "motion_artifact_citations_ok",
            ],
        )
        writer.writeheader()
        for row in results["rows"]:
            writer.writerow(row)

    print("\nRAG explanation evaluation metrics:\n")
    print(json.dumps(results["metrics"], indent=2))
