# Import standard libraries
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.normalize.context_filters import (
    power_context_status,
    bandwidth_context_status,
)

# -------------------------------
# Unit normalization helpers
# -------------------------------

def normalize_current_to_uA(value: float, unit: str) -> float:
    """
    Normalize current values to microamps (uA).

    Parameters:
        value (float): numeric value
        unit (str): unit string (uA, mA, MA, etc.)

    Returns:
        float: value in microamps
    """

    # Normalize unit casing
    unit = unit.strip()

    # Handle common OCR / encoding variants
    if unit in ["µA", "μA", "uA"]:
        return value
    if unit == "mA":
        return value * 1000.0
    if unit == "MA":  # OCR error, almost always means mA
        return value * 1000.0

    # Unknown unit, return None to drop
    return None


def normalize_frequency_to_hz(value: float, unit: str) -> float:
    """
    Normalize frequency values to Hz.

    Parameters:
        value (float): numeric value
        unit (str): unit string (Hz, kHz)

    Returns:
        float: value in Hz
    """

    unit = unit.strip()

    if unit == "Hz":
        return value
    if unit == "kHz":
        return value * 1000.0

    return None


# -------------------------------
# Core normalization logic
# -------------------------------

POWER_MIN_UA = 1.0
POWER_MAX_UA = 1000.0
BW_MIN_HZ = 0.05
BW_MAX_HZ = 150.0
VOLTAGE_MIN_V = 0.5
VOLTAGE_MAX_V = 6.0

def normalize_facts(facts_jsonl_path: str) -> dict:
    """
    Normalize extracted numeric facts into clean engineering summaries.

    Parameters:
        facts_jsonl_path (str): Path to raw facts JSONL

    Returns:
        dict: Normalized facts grouped by entity
    """

    # Load all raw facts
    raw_facts = []
    with open(facts_jsonl_path, "r") as f:
        for line in f:
            raw_facts.append(json.loads(line))

    # Output structure: entity -> normalized properties
    normalized = {}
    parsed_dir = PROJECT_ROOT / "data" / "datasheets" / "parsed"
    parsed_cache = {}
    parsed_doc_ids = {p.stem for p in parsed_dir.glob("*.json")}
    doc_id_to_entity = {}
    for fact in raw_facts:
        fact_doc_id = fact.get("doc_id")
        if fact_doc_id and fact_doc_id in parsed_doc_ids:
            doc_id_to_entity.setdefault(fact_doc_id, fact["entity"])

    # Ensure every parsed datasheet has an entry (even if empty)
    for doc_id in parsed_doc_ids:
        entity_name = doc_id_to_entity.get(doc_id, doc_id.upper())
        if entity_name not in normalized:
            normalized[entity_name] = {
                "power_uA_context": [],
                "power_uA_fallback": [],
                "bandwidth_Hz_context": [],
                "bandwidth_Hz_fallback": [],
                "supply_voltage_ranges": [],
            }

    def get_page_text(doc_id: str, page_number: int) -> str | None:
        if doc_id not in parsed_cache:
            parsed_path = parsed_dir / f"{doc_id}.json"
            if not parsed_path.exists():
                return None
            with open(parsed_path, "r") as pf:
                parsed_cache[doc_id] = json.load(pf)
        parsed = parsed_cache[doc_id]
        if page_number < 1 or page_number > len(parsed["pages"]):
            return None
        return parsed["pages"][page_number - 1]["text"]

    # Process each fact
    for fact in raw_facts:
        entity = fact["entity"]
        prop = fact["property"]
        value_tuple = fact["value"]
        unit = fact["unit"]
        doc_id = fact.get("doc_id", entity.lower())
        page_number = fact.get("page", 1)

        # Skip facts that don't have a parsed datasheet
        if doc_id not in parsed_doc_ids:
            continue

        # Initialize entity entry if needed
        if entity not in normalized:
            normalized[entity] = {
                "power_uA_context": [],
                "power_uA_fallback": [],
                "bandwidth_Hz_context": [],
                "bandwidth_Hz_fallback": [],
                "supply_voltage_ranges": [],
            }

        # ---------------------------
        # Power consumption (context when available, else numeric fallback)
        # ---------------------------
        if prop == "power_consumption":
            try:
                value = float(value_tuple[0])
                power_uA = normalize_current_to_uA(value, unit)
                if power_uA is None:
                    continue

                page_text = get_page_text(doc_id, page_number)
                context_status = power_context_status(page_text)

                # Prefer context matches; fall back to numeric bounds only if context is unknown.
                if context_status == "keep":
                    normalized[entity]["power_uA_context"].append(power_uA)
                elif context_status == "unknown":
                    if POWER_MIN_UA <= power_uA <= POWER_MAX_UA:
                        normalized[entity]["power_uA_fallback"].append(power_uA)
            except Exception:
                continue

        # ---------------------------
        # Bandwidth (context when available, else numeric fallback)
        # ---------------------------
        elif prop == "bandwidth":
            try:
                value = float(value_tuple[0])
                bw_hz = normalize_frequency_to_hz(value, unit)
                if bw_hz is None:
                    continue

                page_text = get_page_text(doc_id, page_number)
                context_status = bandwidth_context_status(page_text)

                # Prefer context matches; fall back to numeric bounds only if context is unknown.
                if context_status == "keep":
                    normalized[entity]["bandwidth_Hz_context"].append(bw_hz)
                elif context_status == "unknown":
                    if BW_MIN_HZ <= bw_hz <= BW_MAX_HZ:
                        normalized[entity]["bandwidth_Hz_fallback"].append(bw_hz)
            except Exception:
                continue

        # ---------------------------
        # Supply voltage range
        # ---------------------------
        elif prop == "supply_voltage_range":
            try:
                v_min = float(value_tuple[0])
                v_max = float(value_tuple[1])

                if VOLTAGE_MIN_V <= v_min <= v_max <= VOLTAGE_MAX_V:
                    normalized[entity]["supply_voltage_ranges"].append(
                        (v_min, v_max)
                    )
            except Exception:
                continue

    return normalized


# -------------------------------
# Conservative summary selection
# -------------------------------

def summarize_entity(entity: str, values: dict) -> dict:
    """
    Create a conservative engineering summary for one entity.

    Parameters:
        entity (str): Part name
        values (dict): Normalized values

    Returns:
        dict: Summary
    """

    summary = {
        "entity": entity,
        "power_max_uA": None,
        "bandwidth_range_Hz": None,
        "supply_voltage_range_V": None
    }

    # Conservative max power
    power_context_values = [
        v for v in values["power_uA_context"]
        if POWER_MIN_UA <= v <= POWER_MAX_UA
    ]
    power_values = power_context_values or values["power_uA_fallback"]
    if power_values:
        power_source = "context" if power_context_values else "fallback"
        summary["power_max_uA"] = {
            "value": max(power_values),
            "source": power_source,
        }

    # Conservative ECG bandwidth range
    bandwidth_context_values = [
        v for v in values["bandwidth_Hz_context"]
        if BW_MIN_HZ <= v <= BW_MAX_HZ
    ]
    bandwidth_values = bandwidth_context_values or values["bandwidth_Hz_fallback"]
    if bandwidth_values:
        bandwidth_source = "context" if bandwidth_context_values else "fallback"
        summary["bandwidth_range_Hz"] = {
            "value": [min(bandwidth_values), max(bandwidth_values)],
            "source": bandwidth_source,
        }

    # Intersection of voltage ranges
    if values["supply_voltage_ranges"]:
        v_mins = [v[0] for v in values["supply_voltage_ranges"]]
        v_maxs = [v[1] for v in values["supply_voltage_ranges"]]
        summary["supply_voltage_range_V"] = {
            "value": [max(v_mins), min(v_maxs)],
            "source": "fallback",
        }

    return summary


# -------------------------------
# Script entry point
# -------------------------------

if __name__ == "__main__":
    # Path to raw extracted facts (relative to project root)
    input_path = PROJECT_ROOT / "data" / "facts" / "datasheet_facts.jsonl"

    # Normalize facts
    normalized_entities = normalize_facts(str(input_path))

    # Summarize each entity
    summaries = []
    for entity, values in normalized_entities.items():
        summaries.append(summarize_entity(entity, values))

    # Write summaries to disk
    output_path = PROJECT_ROOT / "data" / "facts" / "normalized_facts.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w") as f:
        json.dump(summaries, f, indent=2)

    # Print summaries to terminal
    print("\nNormalized Engineering Summaries:\n")
    for s in summaries:
        print(s)
