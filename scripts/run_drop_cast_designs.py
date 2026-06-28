#!/usr/bin/env python3
"""
Run the design pipeline for three specific "drop-cast only" ECG electrode designs.

Prompts provided by user:
1. PEDOT:PSS / AgNW drop-cast recipe (strict material list).
2. Two options (PEDOT:PSS vs AgNW) with QC/failure fixes.
3. Conservative cure protocol (realistic timings).

Flow:
1. Pre-flight (Ollama + Qdrant).
2. Dry run (Ollama).
3. Production run (Claude) -> saves to design_runs/drop_cast/.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Repo root
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

# Load .env manually if needed, or rely on design_pipeline
from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")

from src.design.design_pipeline import run_design_pipeline, run_phase_3b

# Output directory
OUTPUT_DIR = REPO_ROOT / "design_runs" / "drop_cast"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Minimum points in Qdrant to consider "indexing done"
MIN_INDEXED_POINTS = 1000

def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _require_claude_key() -> None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not key.startswith("sk-ant-"):
        print("ERROR: Claude run requires ANTHROPIC_API_KEY in .env")
        sys.exit(1)

def check_indexing_prerequisite() -> bool:
    import requests
    qdrant_url = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/")
    collection_name = os.environ.get("QDRANT_COLLECTION_NAME", "biomedical_wearables_chunks")
    try:
        r = requests.get(f"{qdrant_url}/collections/{collection_name}", timeout=5)
        if r.status_code != 200:
            return False
        data = r.json()
        points = data.get("result", {}).get("points_count") or data.get("result", {}).get("vectors_count") or 0
        return points >= MIN_INDEXED_POINTS
    except:
        return False

def run_system_check() -> bool:
    """Minimal pre-flight check."""
    import requests
    ollama_base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    print(f"[{_ts()}] Pre-flight check:")
    
    # Check Ollama
    try:
        requests.get(f"{ollama_base}/api/tags", timeout=5)
        print(f"  OK Ollama at {ollama_base}")
    except Exception as e:
        print(f"  FAIL Ollama at {ollama_base}: {e}")
        return False
        
    # Check Qdrant
    try:
        requests.get(qdrant_url, timeout=5)
        print(f"  OK Qdrant at {qdrant_url}")
    except Exception as e:
        print(f"  FAIL Qdrant at {qdrant_url}: {e}")
        return False
        
    return True

# --- PROMPTS ---

PROMPT_1 = """You are a lab fabrication assistant. Give me an ECG electrode fabrication recipe using ONLY these materials: PEDOT:PSS, P123, DMSO, AgNW solution, PDMS, Ecoflex (and nothing else unless you ask me first).
Allowed fabrication method: drop casting only.
Do NOT propose flexible PCB, copper traces, soldering, printing, lithography, screen printing, sputtering, evaporation, or cleanroom steps. Design ONLY the skin-contact electrode interface (conductive layer + soft backing + optional encapsulation).
Output must include: BOM, exact mixing ratios, drop volumes per cm², drying/curing temps + times, QC checks, failure modes + fixes."""

PROMPT_2 = """Give two drop-cast ECG electrode recipes:
Option A: PEDOT:PSS-based soft electrode (PEDOT:PSS + DMSO + optional P123) on PDMS/Ecoflex.
Option B: AgNW network electrode (AgNW drop-cast, compatible binder/encapsulation using only PDMS/Ecoflex and/or PEDOT:PSS).
For each option: steps, curing schedule, QC (multimeter resistance), and common failure fixes."""

PROMPT_3 = """Write a drop-cast fabrication protocol for PDMS/Ecoflex-based ECG electrodes using PEDOT:PSS and/or AgNWs.
Important: Do not claim PDMS fully cures in 2 hours at 65°C. Use a conservative range aligned with common lab experience (e.g., 65°C ~4–6 h for robust cure; ~90°C ~2 h) and state uncertainty if needed.
Include “Corrections” section where you explicitly flag and fix any overly optimistic steps."""

def run_one(spec: str, label: str, file_stem: str, dry_run: bool = False) -> bool:
    """Run pipeline, save output (if not dry run). Returns True if valid."""
    print(f"\n[{_ts()}] RUN: {label} (Dry: {dry_run})")
    
    try:
        # If dry run, use Ollama; if production, use Claude (set in main)
        design = run_design_pipeline(spec, verbose=True, two_pass=True)
    except Exception as e:
        print(f"  Pipeline failed: {e}")
        return False

    valid_schema, schema_errors = run_phase_3b(design)
    if not valid_schema:
         print(f"  Schema Fail: {schema_errors}")
    
    # Run design validators if available
    validator_ok = True
    validator_errors = []
    try:
        from src.constraints.design_validators import run_all_design_validators
        validator_ok, validator_errors = run_all_design_validators(design)
    except:
        pass

    if dry_run:
        return True # In dry run, we just want to ensure it runs without crashing

    # Save output
    payload = {
        "meta": { 
            "label": label, 
            "run_at": _ts(), 
            "provider": os.environ.get("DESIGN_LLM_PROVIDER") 
        },
        "input": { "task_spec": spec },
        "design": design,
        "validation": { 
            "valid": valid_schema, 
            "schema_errors": schema_errors,
            "validator_ok": validator_ok, 
            "validator_errors": validator_errors 
        }
    }
    
    path_json = OUTPUT_DIR / f"{file_stem}.json"
    path_md = OUTPUT_DIR / f"{file_stem}.md"
    
    with open(path_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        
    with open(path_md, "w", encoding="utf-8") as f:
        f.write(f"# {label}\n\n")
        f.write(f"**Run:** {_ts()}\n")
        f.write(f"**Provider:** {os.environ.get('DESIGN_LLM_PROVIDER')}\n\n")
        f.write(f"## Prompt\n\n{spec}\n\n")
        f.write(f"## Validation\n\n- Schema: {valid_schema}\n- Design Validators: {validator_ok}\n\n")
        f.write(f"## Design Output\n\n```json\n{json.dumps(design, indent=2, ensure_ascii=False)}\n```\n")
        
    print(f"  Saved to {path_md}")
    return True

def main():
    print(f"[{_ts()}] Starting Drop-Cast Design Generator...")
    
    if not run_system_check():
        print("System check failed.")
        sys.exit(1)
        
    if not check_indexing_prerequisite():
        print("Indexing check failed (Qdrant collection missing or empty).")
        sys.exit(1)

    runs = [
        (PROMPT_1, "Design 1: Strict Drop-Cast Recipe", "dropcast_01_strict"),
        (PROMPT_2, "Design 2: Two Options (PEDOT vs AgNW)", "dropcast_02_options"),
        (PROMPT_3, "Design 3: Conservative Cure Protocol", "dropcast_03_conservative"),
    ]

    # DRY RUN (Ollama)
    print("\n" + "="*50)
    print("PHASE 1: Dry Run (Ollama)")
    print("="*50)
    os.environ["DESIGN_LLM_PROVIDER"] = "ollama"
    
    # We'll just run the first one dry to save time/noise, or all 3? 
    # Let's run all 3 to ensure prompts don't break the pipeline logic.
    dry_ok = True
    for spec, label, stem in runs:
        if not run_one(spec, label, stem, dry_run=True):
            dry_ok = False
            print(f"Dry run failed for: {label}")
            break
            
    if not dry_ok:
        print("Dry run failed. Aborting before using Claude.")
        sys.exit(1)

    # REAL RUN (Claude)
    print("\n" + "="*50)
    print("PHASE 2: Production Run (Claude)")
    print("="*50)
    
    _require_claude_key()
    os.environ["DESIGN_LLM_PROVIDER"] = "claude"
    os.environ["ANTHROPIC_MODEL"] = "claude-opus-4-6" 
    
    for spec, label, stem in runs:
        run_one(spec, label, stem, dry_run=False)
        
    print(f"\n[{_ts()}] Done. Output in {OUTPUT_DIR}")

if __name__ == "__main__":
    main()
