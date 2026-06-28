"""
Count downloaded datasheet PDFs by device category. For ECG device design: ECG front-end,
op amps, ADCs, MCUs, power, etc.
"""
import json
from pathlib import Path
from collections import defaultdict

_REPO_ROOT = Path(__file__).resolve().parents[2]
META_LOG = _REPO_ROOT / "data" / "metadata" / "acquisition_log.jsonl"
OUT_DIR = _REPO_ROOT / "data" / "raw" / "datasheets"

# Part prefix/family -> category (order matters: more specific first)
ECG_FRONTEND_PARTS = frozenset({
    "ads1291", "ads1292", "ads1292r", "ads1293", "ads1294", "ads1294r", "ads1295", "ads1296", "ads1297", "ads1298", "ads1299",
    "ads1299-4", "ads1299-6", "ads1192",
    "ina128", "ina129", "ina321", "ina326", "ina826", "ina828", "ina849",
})

def part_to_category(part: str) -> str:
    p = part.lower().strip()
    if p in ECG_FRONTEND_PARTS:
        return "ECG / biopotential front-end"
    if p.startswith("ads129") or p.startswith("ads119"):
        return "ECG / biopotential front-end"
    if p.startswith("ads128"):
        return "ADC (precision / sigma-delta)"
    if p.startswith("ads") or p.startswith("adc"):
        return "ADC"
    if p.startswith("tms320"):
        return "DSP / signal processing"
    if p.startswith("tlv320") or p.startswith("tlv320aic") or p.startswith("tlv320dac"):
        return "Audio (codec / DAC / amp)"
    if p.startswith("pcm") or p.startswith("tas") or p.startswith("tac") or p.startswith("src419") or p.startswith("src438") or p.startswith("src439") or p.startswith("src442") or p.startswith("src448") or p.startswith("src449"):
        return "Audio (codec / DAC / amp)"
    if p.startswith("dac") or p in ("tlc549", "tlc5542", "tlc5615", "tlc5620"):
        return "DAC"
    if any(p.startswith(x) for x in ("lm358", "lm324", "lm386", "lm393", "lm348", "lm431", "lm4562")):
        return "Op amp / comparator"
    if p.startswith("tl0") or p.startswith("tl07") or p.startswith("tl08") or p.startswith("tl43"):
        return "Op amp / comparator"
    if p.startswith("tlc07") or p.startswith("tlc08"):
        return "Op amp / comparator"
    if p.startswith("opa") or p.startswith("ths"):
        return "Op amp / comparator"
    if p.startswith("ina") and p not in ECG_FRONTEND_PARTS:
        return "Interface / current-sense"
    if any(p.startswith(x) for x in ("msp430", "tm4c", "lm3s")):
        return "MCU / processor"
    if any(p.startswith(x) for x in ("cc26", "cc13", "cc25", "cc32", "cc11", "cc12")):
        return "Wireless / connectivity"
    if p.startswith("tps") or p.startswith("tlv") or p.startswith("tl49") or p.startswith("tl50"):
        return "Power / PMIC"
    if p.startswith("bq") or p.startswith("ucc") or p.startswith("uc28") or p.startswith("uc38"):
        return "Power / PMIC"
    if p.startswith("ref") or p == "lm4040":
        return "Reference"
    if p.startswith("sn74") or p.startswith("sn65") or p.startswith("sn75"):
        return "Logic / interface"
    if p.startswith("cd40") or p.startswith("cd54") or p.startswith("cd74"):
        return "Logic (CD4xxx)"
    if p.startswith("drv"):
        return "Motor / driver"
    if p.startswith("tmp") or p.startswith("lmx") or p.startswith("lmk") or p.startswith("cdce") or p.startswith("cdcm"):
        return "Other (clock / temp / misc)"
    if p.startswith("src"):
        return "Audio (codec / DAC / amp)"
    if p.startswith("ne555") or p.startswith("lm555"):
        return "Timer / oscillator"
    return "Other"


def get_part_from_filename(filename: str):
    """e.g. 240b5823c75e_ti_adc124s101.pdf -> adc124s101"""
    if "_" not in filename or not filename.lower().endswith(".pdf"):
        return None
    rest = filename.split("_", 1)[1]
    if rest.lower().endswith(".pdf"):
        rest = rest[:-4]
    if rest.lower().startswith("ti_"):
        rest = rest[3:]
    elif rest.lower().startswith("st_"):
        rest = rest[3:]
    return rest.lower() if rest else None


def count_by_category_from_log() -> dict[str, int]:
    counts = defaultdict(int)
    if not META_LOG.exists():
        return dict(counts)
    with open(META_LOG, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                fn = entry.get("filename") or ""
                part = get_part_from_filename(fn)
                if part:
                    cat = part_to_category(part)
                    counts[cat] += 1
            except json.JSONDecodeError:
                pass
    return dict(counts)


def count_by_category_from_dir() -> dict[str, int]:
    """Fallback: infer from files on disk (same filename convention)."""
    counts = defaultdict(int)
    if not OUT_DIR.exists():
        return dict(counts)
    for p in OUT_DIR.iterdir():
        if not p.is_file() or not p.suffix.lower() == ".pdf":
            continue
        part = get_part_from_filename(p.name)
        if part:
            cat = part_to_category(part)
            counts[cat] += 1
    return dict(counts)


def main():
    counts = count_by_category_from_log()
    if not counts:
        counts = count_by_category_from_dir()
    total = sum(counts.values())
    print("Datasheets by device category (ECG device design context)\n")
    for cat in sorted(counts.keys(), key=lambda c: (-counts[c], c)):
        pct = (100.0 * counts[cat] / total) if total else 0
        print(f"  {counts[cat]:4d}  ({pct:5.1f}%)  {cat}")
    print(f"\n  {total:4d}  (100.0%)  TOTAL")


if __name__ == "__main__":
    main()
