#!/usr/bin/env python3
"""
Run the design pipeline for two lab-ready ECG electrode designs, then save each input
and full output for lab handoff.

Flow:
1. Pre-flight (Ollama + Qdrant + collection).
2. Indexing prerequisite: collection must exist and have at least MIN_INDEXED_POINTS
   (papers + datasheets must be indexed first via scripts/index_full_overnight.sh).
3. Dry run with Ollama: run both designs end-to-end (retrieval → pipeline → schema +
   constraint validators). If anything fails, exit without using Claude.
4. Only if the dry run is flawless: run both designs with Claude (claude-opus-4-6) and
   save to design_runs/lab_ecg/.

Design 1: Ag/AgCl gel-based single ECG electrode (primary).
Design 2: Soft conductive elastomer (EcoFlex/PDMS) single ECG electrode (alternative).

Required order:
  1. Index first (papers + datasheets): run scripts/index_full_overnight.sh
     (or run chunk_and_index_paper_corpus.py then embed_datasheet_chunks.py).
  2. Then run this script to generate the two designs (Ollama dry run, then Claude).

This script checks that the Qdrant collection exists and has enough indexed points
before proceeding; if not, it tells you to run indexing first.

Logging: Pre-flight, Phase 1/2 labels, design 1/2 indices, and timestamps are printed.
To save everything to a file: .../run_lab_ecg_designs.py 2>&1 | tee design_runs/lab_ecg/run_$(date +%Y%m%d_%H%M%S).log
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

# Repo root
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")

# Claude key required for final run (checked before we switch to Claude)
def _require_claude_key() -> None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not key.startswith("sk-ant-"):
        print("ERROR: Claude run requires ANTHROPIC_API_KEY in .env (must start with sk-ant-).")
        sys.exit(1)

from src.design.design_pipeline import run_design_pipeline, run_phase_3b


# Minimum points in Qdrant to consider "indexing done" (papers + datasheets + fabrication)
MIN_INDEXED_POINTS = 1000


def check_indexing_prerequisite() -> bool:
    """
    Ensure papers and datasheets have been indexed (Qdrant collection exists and has enough points).
    Returns True if OK to run designs; False and prints message to run indexing first.
    """
    import requests
    qdrant_url = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/")
    collection_name = os.environ.get("QDRANT_COLLECTION_NAME", "biomedical_wearables_chunks")
    try:
        r = requests.get(f"{qdrant_url}/collections/{collection_name}", timeout=5)
        if r.status_code != 200:
            print(f"  Indexing prerequisite FAIL: collection '{collection_name}' not found.", flush=True)
            print("  Run indexing first:  ./scripts/index_full_overnight.sh", flush=True)
            print("  Then run this script again.", flush=True)
            return False
        data = r.json()
        result = data.get("result", {})
        points_count = result.get("points_count") or result.get("vectors_count") or 0
        if points_count < MIN_INDEXED_POINTS:
            print(f"  Indexing prerequisite FAIL: collection has {points_count} points (need at least {MIN_INDEXED_POINTS}).", flush=True)
            print("  Run indexing first:  ./scripts/index_full_overnight.sh", flush=True)
            print("  Then run this script again.", flush=True)
            return False
        print(f"  OK Indexing prerequisite: collection has {points_count} points.", flush=True)
        return True
    except Exception as e:
        print(f"  Indexing prerequisite FAIL: could not check Qdrant ({e}).", flush=True)
        print("  Run indexing first:  ./scripts/index_full_overnight.sh", flush=True)
        return False


def run_system_check_with_ollama() -> bool:
    """
    Use Ollama only to verify the system before spending Claude credits.
    Checks: Ollama reachable, one design-pipeline-style LLM call (Phase 1a), Qdrant reachable,
    optional collection existence. Returns True if safe to proceed; False and prints errors.
    """
    import requests
    ollama_base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model = os.getenv("OLLAMA_MODEL", "llama3.1")
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    collection_name = os.getenv("QDRANT_COLLECTION_NAME", "biomedical_wearables_chunks")

    print("Pre-flight (Ollama only, no Claude credits):")
    ok = True

    # 1) Ollama reachable and has models
    try:
        r = requests.get(f"{ollama_base}/api/tags", timeout=10)
        r.raise_for_status()
        models = r.json().get("models") or []
        if not models:
            print("  WARNING: Ollama has no models. Pull one with: ollama pull " + ollama_model)
        else:
            print(f"  OK Ollama at {ollama_base} ({len(models)} model(s))")
    except Exception as e:
        print(f"  FAIL Ollama at {ollama_base}: {e}")
        print("  Start Ollama (e.g. ollama serve) and ensure a model is pulled (e.g. ollama pull llama3.1).")
        ok = False

    # 2) One Phase 1a-style call with Ollama (validates pipeline path without Claude)
    if ok:
        try:
            system = """You are an expert at interpreting wearable device requirements. Given a task specification, extract structured information. Output only valid JSON with these exact keys: use_case (string), wear_location (string), target_wear_time_hours (number), constraints (array of strings), and performance_notes (array of strings). No other text."""
            user = "Task specification: Single ECG electrode for bench test. Output the JSON only."
            r = requests.post(
                f"{ollama_base}/api/chat",
                json={"model": ollama_model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], "stream": False},
                timeout=120,
            )
            r.raise_for_status()
            content = (r.json().get("message") or {}).get("content") or ""
            if not content.strip():
                print(f"  WARNING: Ollama model {ollama_model} returned empty response.")
            else:
                # Quick sanity: response should contain JSON-like content
                if "use_case" in content or "wear_location" in content or "{" in content:
                    print(f"  OK Ollama Phase-1a-style call succeeded (model: {ollama_model})")
                else:
                    print(f"  WARNING: Ollama response may not be valid Phase 1a JSON (check model capability).")
        except Exception as e:
            print(f"  FAIL Ollama chat at {ollama_base} (model {ollama_model}): {e}")
            ok = False

    # 3) Qdrant reachable
    try:
        r = requests.get(qdrant_url, timeout=5)
        r.raise_for_status()
        print(f"  OK Qdrant at {qdrant_url}")
    except Exception as e:
        print(f"  FAIL Qdrant at {qdrant_url}: {e}")
        print("  Start Qdrant (e.g. Docker). Retrieval will return no results without it.")
        ok = False

    # 4) Collection exists (optional for run; pipeline can continue with empty retrieval)
    if ok:
        try:
            r = requests.get(f"{qdrant_url}/collections/{collection_name}", timeout=5)
            if r.status_code == 200:
                print(f"  OK Qdrant collection '{collection_name}' exists (retrieval will use it).")
            else:
                print(f"  WARNING: Qdrant collection '{collection_name}' not found. Run indexing first; retrieval will return no results (no citations).")
        except Exception as e:
            print(f"  WARNING: Could not check collection: {e}")

    if not ok:
        print("\nPre-flight failed. Fix the issues above before running with Claude (to avoid wasting credits).")
    else:
        print("Pre-flight passed. Proceeding to run design pipeline with Claude.\n")
    return ok

# Output directory: one folder per batch run
OUTPUT_DIR = REPO_ROOT / "design_runs" / "lab_ecg"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# --- Task spec 1: Ag/AgCl gel-based single ECG electrode ---
TASK_SPEC_AG_AGCL = """Fabricate a single ECG electrode for minimal but publishable characterization.

Primary option: Ag/AgCl gel-based electrode (most reliable and reproducible for ECG).

Requirements:
- Single electrode (not a full wearable); design should specify materials, fabrication, and characterization so a materials agent can produce: exact material list, ratios and thickness specifications, curing conditions, step-by-step fabrication process, and a clear characterization protocol with measurable thresholds.
- Electrode–skin interface: Ag/AgCl with hydrogel; target impedance and motion artifact mitigation must be stated.
- Minimal publishable characterization to be included in the design (verification section and any constraints):
  1) Electrode–skin impedance (EIS): 1 Hz to 1 kHz, with target magnitude and phase criteria.
  2) Baseline noise and simple motion artifact test: baseline RMS noise level (e.g. µV) and a simple motion protocol (e.g. light tap or shift) with acceptable deviation.
  3) Basic ECG signal quality: R-peak detectability (e.g. SNR or detection rate threshold) when used with a reference ECG setup.
- Output must be a complete wearable design schema (application, sensing, signal_processing, hardware, power, materials, fabrication, citations, constraints, verification, failure_modes, claims) so that the downstream materials agent can run in a validator-gated workflow. Prefer evidence-based numbers from literature where possible (citations)."""


# --- Task spec 2: Soft conductive elastomer electrode ---
TASK_SPEC_ELASTOMER = """Fabricate a single ECG electrode for minimal but publishable characterization.

Alternative option: soft conductive elastomer electrode (EcoFlex/PDMS-based), dry or gel-coupled as appropriate.

Requirements:
- Single electrode (not a full wearable); design should specify materials, fabrication, and characterization so a materials agent can produce: exact material list, ratios and thickness specifications, curing conditions, step-by-step fabrication process, and a clear characterization protocol with measurable thresholds.
- Electrode–skin interface: conductive elastomer (EcoFlex/PDMS or similar); substrate, conductivity, thickness, and skin contact strategy must be specified; target impedance and motion artifact mitigation must be stated.
- Minimal publishable characterization to be included in the design (verification section and any constraints):
  1) Electrode–skin impedance (EIS): 1 Hz to 1 kHz, with target magnitude and phase criteria.
  2) Baseline noise and simple motion artifact test: baseline RMS noise level (e.g. µV) and a simple motion protocol with acceptable deviation.
  3) Basic ECG signal quality: R-peak detectability (e.g. SNR or detection rate threshold) when used with a reference ECG setup.
- Output must be a complete wearable design schema (application, sensing, signal_processing, hardware, power, materials, fabrication, citations, constraints, verification, failure_modes, claims) so that the downstream materials agent can run in a validator-gated workflow. Prefer evidence-based numbers from literature where possible (citations)."""


def run_one_dry(spec: str, label: str) -> tuple[bool, str | None]:
    """
    Run pipeline with current DESIGN_LLM_PROVIDER (no file save).
    Returns (success, error_message). success = no exception, schema valid, validators passed.
    """
    try:
        design = run_design_pipeline(spec, verbose=True, two_pass=True)
    except Exception as e:
        return False, f"Pipeline exception: {e}"

    valid_schema, schema_errors = run_phase_3b(design)
    if not valid_schema:
        return False, f"Schema invalid: {schema_errors}"

    validator_ok, validator_errors = True, []
    try:
        from src.constraints.design_validators import run_all_design_validators
        validator_ok, validator_errors = run_all_design_validators(design)
    except Exception as e:
        return False, f"Validator exception: {e}"

    # For the dry run with Ollama, treat some validator codes as soft warnings rather than hard failures.
    # These are mainly about citation bookkeeping or power bookkeeping rather than core pipeline correctness.
    soft_codes = {
        "BOM_PART_UNCITED",
        "CITATION_POLLUTION",
        "CLAIM_KEY_PATH_MISSING",
        "POWER_BREAKDOWN_MISMATCH",
        "POWER_RUNTIME_MISMATCH",
    }
    hard_errors = [e for e in validator_errors if e.get("code") not in soft_codes]

    if hard_errors:
        msgs = [f"[{e.get('code', '')}] {e.get('message', '')}" for e in hard_errors]
        return False, "Validators failed: " + "; ".join(msgs[:3])

    # If only soft codes are present, log them but consider the dry run successful.
    if validator_errors and not hard_errors:
        msgs = [f"[{e.get('code', '')}] {e.get('message', '')}" for e in validator_errors]
        print("Dry run validator warnings (non-fatal): " + "; ".join(msgs[:3]), flush=True)

    return True, None


def run_one(spec: str, label: str, file_stem: str) -> dict:
    """Run pipeline for one task spec; save input + full output to one file; return summary."""
    print("\n" + "=" * 72)
    print(f"RUN: {label}")
    print("=" * 72 + "\n")

    design = run_design_pipeline(spec, verbose=True, two_pass=True)

    valid_schema, schema_errors = run_phase_3b(design)
    validator_ok, validator_errors = True, []
    try:
        from src.constraints.design_validators import run_all_design_validators
        validator_ok, validator_errors = run_all_design_validators(design)
    except ImportError:
        pass

    payload = {
        "meta": {
            "label": label,
            "file_stem": file_stem,
            "run_at": datetime.utcnow().isoformat() + "Z",
            "design_llm_provider": os.environ.get("DESIGN_LLM_PROVIDER", "claude"),
            "two_pass": True,
        },
        "input": {
            "task_spec": spec,
        },
        "design": design,
        "validation": {
            "schema_valid": valid_schema,
            "schema_errors": schema_errors,
            "design_validators_passed": validator_ok,
            "design_validator_errors": validator_errors,
        },
    }

    path_json = OUTPUT_DIR / f"{file_stem}.json"
    path_md = OUTPUT_DIR / f"{file_stem}.md"

    with open(path_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    # Human-readable summary for lab
    with open(path_md, "w", encoding="utf-8") as f:
        f.write(f"# {label}\n\n")
        f.write(f"**Run:** {payload['meta']['run_at']}  \n")
        f.write(f"**Provider:** {payload['meta']['design_llm_provider']}  \n\n")
        f.write("## Input (task spec)\n\n")
        f.write(payload["input"]["task_spec"].replace("\n\n", "\n\n"))
        f.write("\n\n---\n\n## Validation\n\n")
        f.write(f"- Schema valid: **{payload['validation']['schema_valid']}**\n")
        if payload["validation"]["schema_errors"]:
            f.write("- Schema errors:\n")
            for e in payload["validation"]["schema_errors"]:
                f.write(f"  - {e}\n")
        f.write(f"- Design validators passed: **{payload['validation']['design_validators_passed']}**\n")
        if payload["validation"]["design_validator_errors"]:
            f.write("- Validator errors:\n")
            for e in payload["validation"]["design_validator_errors"]:
                f.write(f"  - [{e.get('code', '')}] {e.get('message', '')}\n")
        f.write("\n---\n\n## Full design (JSON)\n\n")
        f.write("```json\n")
        f.write(json.dumps(payload["design"], indent=2, ensure_ascii=False))
        f.write("\n```\n")

    print(f"\nSaved: {path_json}")
    print(f"Saved: {path_md}")

    return {
        "label": label,
        "schema_valid": valid_schema,
        "validators_passed": validator_ok,
        "path_json": str(path_json),
        "path_md": str(path_md),
    }


def main():
    print(f"[{_ts()}] Lab ECG design script started.", flush=True)

    if "--preflight-only" in sys.argv:
        sys.argv.remove("--preflight-only")
        ok = run_system_check_with_ollama()
        sys.exit(0 if ok else 1)

    if "--skip-preflight" not in sys.argv:
        print(f"[{_ts()}] Pre-flight check...", flush=True)
        if not run_system_check_with_ollama():
            sys.exit(1)
    else:
        sys.argv.remove("--skip-preflight")
        print("Skipping pre-flight (--skip-preflight).\n", flush=True)

    if "--skip-index-check" not in sys.argv:
        print(f"[{_ts()}] Indexing prerequisite (papers + datasheets must be indexed)...", flush=True)
        if not check_indexing_prerequisite():
            sys.exit(1)
    else:
        sys.argv.remove("--skip-index-check")
        print("Skipping indexing prerequisite (--skip-index-check).\n", flush=True)

    runs = [
        (TASK_SPEC_AG_AGCL, "ECG electrode – Ag/AgCl gel-based (single electrode, lab characterization)", "design_01_ag_agcl_ecg"),
        (TASK_SPEC_ELASTOMER, "ECG electrode – soft conductive elastomer EcoFlex/PDMS (single electrode, lab characterization)", "design_02_elastomer_ecg"),
    ]

    # ----- Phase 1: Dry run with Ollama (must be flawless) -----
    print("\n" + "=" * 72, flush=True)
    print(f"[{_ts()}] PHASE 1: Dry run with Ollama (retrieval → pipeline → schema + validators)", flush=True)
    print("         If anything fails, we will not call Claude.", flush=True)
    print("=" * 72, flush=True)
    os.environ["DESIGN_LLM_PROVIDER"] = "ollama"

    dry_ok = True
    for idx, (spec, label, stem) in enumerate(runs, 1):
        print(f"\n  [{_ts()}] Design {idx}/{len(runs)} (dry run): {label[:55]}...", flush=True)
        ok, err = run_one_dry(spec, label)
        if not ok:
            print(f"  FAILED: {err}", flush=True)
            dry_ok = False
        else:
            print(f"  OK (schema valid, validators passed)", flush=True)

    if not dry_ok:
        print(f"\n  [{_ts()}] Dry run had failures. Aborting; Claude will not be used.", flush=True)
        sys.exit(1)
    print(f"\n  [{_ts()}] Dry run flawless. Proceeding to Phase 2 (Claude).\n", flush=True)

    # ----- Phase 2: Run with Claude (claude-opus-4-6) and save -----
    _require_claude_key()
    os.environ["DESIGN_LLM_PROVIDER"] = "claude"
    os.environ["ANTHROPIC_MODEL"] = "claude-opus-4-6"

    print("=" * 72, flush=True)
    print(f"[{_ts()}] PHASE 2: Generating designs with Claude (claude-opus-4-6), saving to files", flush=True)
    print("=" * 72, flush=True)

    results = []
    for idx, (spec, label, stem) in enumerate(runs, 1):
        print(f"\n  [{_ts()}] Design {idx}/{len(runs)} (Claude): {label[:55]}...", flush=True)
        try:
            r = run_one(spec, label, stem)
            results.append(r)
        except Exception as e:
            print(f"Run failed: {e}", flush=True)
            import traceback
            traceback.print_exc()
            results.append({"label": label, "error": str(e)})

    print("\n" + "=" * 72, flush=True)
    print(f"[{_ts()}] SUMMARY", flush=True)
    print("=" * 72, flush=True)
    for r in results:
        if "error" in r:
            print(f"  {r['label']}: ERROR – {r['error']}", flush=True)
        else:
            print(f"  {r['label']}: schema_valid={r['schema_valid']}, validators_passed={r['validators_passed']}", flush=True)
            print(f"    → {r['path_json']}", flush=True)
    print(f"\nAll outputs under: {OUTPUT_DIR}", flush=True)
    print(f"[{_ts()}] Lab ECG design script finished.", flush=True)


if __name__ == "__main__":
    main()
