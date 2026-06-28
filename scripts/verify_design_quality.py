
import sys
import json
import os
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
load_dotenv()

from src.design.design_pipeline import run_design_pipeline

def run_test(name, prompt):
    print(f"\n{'='*60}")
    print(f"TEST: {name}")
    print(f"PROMPT: {prompt}")
    print(f"{'='*60}\n")
    
    try:
        design = run_design_pipeline(prompt, verbose=True)
        
        print(f"\n--- RESULT: {name} ---")
        print(json.dumps(design.get("application", {}), indent=2))
        print("Sensing:", json.dumps(design.get("sensing", {}), indent=2))
        print("Power:", json.dumps(design.get("power", {}), indent=2))
        
        # Check citations
        citations = design.get("citations", [])
        print(f"Citations: {len(citations)}")
        
        # Check validators
        from src.constraints.design_validators import run_all_design_validators
        valid, errors = run_all_design_validators(design)
        if valid:
            print("Validators: PASS")
        else:
            print(f"Validators: FAIL ({len(errors)} errors)")
            for e in errors:
                print(f"  - [{e.get('code')}] {e.get('message')}")
                
    except Exception as e:
        print(f"CRASH: {e}")
        import traceback
        traceback.print_exc()

def main():
    # 1. The "Impossible" Request (should fail or pivot)
    run_test("Impossible Wrist 3-Lead", "continuous 24-hour 3-lead ECG monitoring on a single wrist, low power")
    
    # 2. Feasible Chest Patch
    run_test("Feasible Chest Patch", "disposable chest patch for 7-day single-lead ECG monitoring")
    
    # 3. Feasible Wrist PPG
    run_test("Feasible Wrist PPG", "wrist-worn heart rate variability monitor using optical sensors")

if __name__ == "__main__":
    main()
