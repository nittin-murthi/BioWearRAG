# Import standard libraries
import json
import re
import sys
from pathlib import Path

# Resolve project root (parent of src/)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# Define regex patterns for ECG AFE numeric properties
AFE_PATTERNS = {
    "input_referred_noise": re.compile(
        r"([0-9]+(?:\.[0-9]+)?)\s*(µV|uV)\s*rms",
        re.IGNORECASE
    ),
    "supply_voltage_range": re.compile(
        r"([0-9]+(?:\.[0-9]+)?)\s*V\s*(?:to|-)\s*([0-9]+(?:\.[0-9]+)?)\s*V",
        re.IGNORECASE
    ),
    "bandwidth": re.compile(
        r"([0-9]+(?:\.[0-9]+)?)\s*(Hz|kHz)",
        re.IGNORECASE
    ),
    "power_consumption": re.compile(
        r"([0-9]+(?:\.[0-9]+)?)\s*(µA|uA|mA)",
        re.IGNORECASE
    )
}


def extract_numeric_facts(parsed_json_path: str) -> list:
    """
    Extract numeric ECG AFE facts from parsed datasheet JSON.

    Parameters:
        parsed_json_path (str): Path to parsed datasheet JSON

    Returns:
        list: Extracted numeric facts
    """

    # Load parsed datasheet JSON
    with open(parsed_json_path, "r") as f:
        datasheet = json.load(f)

    # Initialize list to store extracted facts
    facts = []

    # Iterate through pages
    for page in datasheet["pages"]:
        # Get page text
        text = page["text"]

        # Iterate through defined patterns
        for property_name, pattern in AFE_PATTERNS.items():
            # Find all matches on this page
            for match in pattern.finditer(text):
                # Build fact record
                fact = {
                    "entity": datasheet["doc_id"].upper(),
                    "property": property_name,
                    "value": match.groups(),
                    "unit": match.groups()[-1],
                    "page": page["page_number"],
                    "source": "datasheet",
                    "doc_id": datasheet["doc_id"]
                }

                # Append fact to list
                facts.append(fact)

    # Return all extracted facts
    return facts


def write_facts_to_jsonl(facts: list, output_path: str) -> None:
    """
    Write extracted facts to a JSONL file.

    Parameters:
        facts (list): Extracted numeric facts
        output_path (str): Output JSONL file path
    """

    # Ensure output directory exists
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    # Write each fact as one JSON line
    with open(output_path, "w") as f:
        for fact in facts:
            f.write(json.dumps(fact) + "\n")


# Allow running as a script
if __name__ == "__main__":
    # Path to parsed AD8232 datasheet (relative to project root)
    parsed_path = PROJECT_ROOT / "data" / "datasheets" / "parsed" / "ad8232.json"

    if not parsed_path.exists():
        print(
            f"Parsed file not found: {parsed_path}\n"
            "Run parse_datasheets.py first to generate it:\n"
            "  python src/parse/parse_datasheets.py",
            file=sys.stderr,
        )
        sys.exit(1)

    # Extract numeric facts
    extracted_facts = extract_numeric_facts(str(parsed_path))

    # Write facts to JSONL
    write_facts_to_jsonl(
        extracted_facts,
        output_path="data/facts/datasheet_facts.jsonl"
    )

    # Print summary to terminal
    print(f"Extracted {len(extracted_facts)} numeric facts")