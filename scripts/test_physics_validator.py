
import sys
import unittest
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.constraints.design_validators import validate_physical_feasibility

class TestPhysicsValidator(unittest.TestCase):
    def test_impossible_wrist_3_lead(self):
        design = {
            "application": {
                "use_case": "3-lead ECG monitoring",
                "wear_location": "wrist"
            },
            "sensing": {
                "signals": [{"signal_type": "ECG", "description": "3-lead"}]
            },
            "assumptions": [],
            "constraints": []
        }
        errors = validate_physical_feasibility(design)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["code"], "PHYSICS_IMPOSSIBLE_ECG_LEADS")

    def test_feasible_wrist_1_lead_with_touch(self):
        design = {
            "application": {
                "use_case": "1-lead ECG",
                "wear_location": "wrist"
            },
            "sensing": {
                "signals": [{"signal_type": "ECG"}]
            },
            "assumptions": ["User touches electrode with other hand"],
            "constraints": []
        }
        errors = validate_physical_feasibility(design)
        self.assertEqual(len(errors), 0)

    def test_feasible_chest_3_lead(self):
        design = {
            "application": {
                "use_case": "3-lead ECG",
                "wear_location": "chest"
            },
            "sensing": {
                "signals": [{"signal_type": "ECG"}]
            },
            "assumptions": [],
            "constraints": []
        }
        errors = validate_physical_feasibility(design)
        self.assertEqual(len(errors), 0)

if __name__ == "__main__":
    unittest.main()
