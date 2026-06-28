# Lab ECG electrode design runs

This folder holds outputs from `scripts/run_lab_ecg_designs.py` for two single-electrode designs:

1. **Ag/AgCl gel-based** – primary option (most reliable/reproducible).
2. **Soft conductive elastomer (EcoFlex/PDMS)** – alternative.

Each run produces:
- `design_01_ag_agcl_ecg.json` / `design_02_elastomer_ecg.json` – full payload (input, design, validation).
- `design_01_ag_agcl_ecg.md` / `design_02_elastomer_ecg.md` – human-readable report for the lab.

## How to run

1. Set in `.env`: `ANTHROPIC_API_KEY=sk-ant-...` and `DESIGN_LLM_PROVIDER=claude`.
2. From repo root: `.venv/bin/python scripts/run_lab_ecg_designs.py`

Outputs are written here after each run.
