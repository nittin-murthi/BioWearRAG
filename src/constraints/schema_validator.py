import json
from jsonschema import Draft202012Validator
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "wearable_design.schema.json"


def validate_design_json(design: dict):
    with open(SCHEMA_PATH, "r") as f:
        schema = json.load(f)

    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(design), key=lambda e: e.path)

    if errors:
        return False, [
            {
                "path": list(err.path),
                "message": err.message
            }
            for err in errors
        ]

    return True, []
