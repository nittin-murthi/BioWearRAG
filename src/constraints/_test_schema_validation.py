from schema_validator import validate_design_json

example_design = {
    "application": {
        "use_case": "Tremor monitoring",
        "wear_location": "wrist",
        "target_wear_time_hours": 24
    },
    "sensing": {
        "signals": [
            {
                "signal_type": "acceleration",
                "sensor_type": "IMU"
            }
        ],
        "sampling_rate_hz": 100
    },
    "signal_processing": {
        "pipeline": [
            {
                "step": "bandpass_filter",
                "parameters": {
                    "low_hz": 3,
                    "high_hz": 15
                }
            }
        ]
    },
    "hardware": {
        "mcu": "nRF52840",
        "wireless": "BLE",
        "adc_bits": 12,
        "memory_kb": 256
    },
    "power": {
        "battery_capacity_mAh": 120,
        "estimated_average_current_mA": 5,
        "estimated_runtime_hours": 24
    },
    "materials": {
        "skin_contact_layer": "medical-grade silicone",
        "substrate": "PDMS",
        "encapsulation": "parylene-C",
        "thickness_um": 200,
        "max_strain_percent": 30
    },
    "fabrication": {
        "process_steps": [
            "spin coat PDMS",
            "laser cut substrate",
            "encapsulate with parylene"
        ]
    },
    "citations": []
}

valid, errors = validate_design_json(example_design)

print("VALID:", valid)
if errors:
    print(errors)
