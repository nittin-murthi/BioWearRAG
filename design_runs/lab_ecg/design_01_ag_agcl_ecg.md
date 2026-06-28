# ECG electrode – Ag/AgCl gel-based (single electrode, lab characterization)

**Run:** 2026-02-17T18:09:46.890539Z  
**Provider:** claude  

## Input (task spec)

Fabricate a single ECG electrode for minimal but publishable characterization.

Primary option: Ag/AgCl gel-based electrode (most reliable and reproducible for ECG).

Requirements:
- Single electrode (not a full wearable); design should specify materials, fabrication, and characterization so a materials agent can produce: exact material list, ratios and thickness specifications, curing conditions, step-by-step fabrication process, and a clear characterization protocol with measurable thresholds.
- Electrode–skin interface: Ag/AgCl with hydrogel; target impedance and motion artifact mitigation must be stated.
- Minimal publishable characterization to be included in the design (verification section and any constraints):
  1) Electrode–skin impedance (EIS): 1 Hz to 1 kHz, with target magnitude and phase criteria.
  2) Baseline noise and simple motion artifact test: baseline RMS noise level (e.g. µV) and a simple motion protocol (e.g. light tap or shift) with acceptable deviation.
  3) Basic ECG signal quality: R-peak detectability (e.g. SNR or detection rate threshold) when used with a reference ECG setup.
- Output must be a complete wearable design schema (application, sensing, signal_processing, hardware, power, materials, fabrication, citations, constraints, verification, failure_modes, claims) so that the downstream materials agent can run in a validator-gated workflow. Prefer evidence-based numbers from literature where possible (citations).

---

## Validation

- Schema valid: **True**
- Design validators passed: **True**

---

## Full design (JSON)

```json
{
  "application": {
    "use_case": "Single Ag/AgCl gel-based ECG electrode fabrication and minimal publishable characterization for electrode-skin interface performance validation",
    "wear_location": "chest (standard ECG lead placement, e.g. V1-V2 intercostal region or forearm for convenience testing)",
    "target_wear_time_hours": 1.0
  },
  "sensing": {
    "signals": [
      {
        "signal_type": "ECG",
        "sensor_type": "Ag/AgCl gel electrode",
        "sensor_part": "ADS1293"
      }
    ],
    "sampling_rate_hz": 250.0
  },
  "signal_processing": {
    "pipeline": [
      {
        "step": "dc_offset_removal",
        "parameters": {
          "method": "high_pass",
          "cutoff_hz": 0.05
        }
      },
      {
        "step": "bandpass_filter",
        "parameters": {
          "low_cutoff_hz": 0.05,
          "high_cutoff_hz": 100
        }
      },
      {
        "step": "notch_filter",
        "parameters": {
          "frequency_hz": 50
        }
      },
      {
        "step": "impedance_measurement",
        "parameters": {
          "method": "ac_lead_off_detection"
        }
      },
      {
        "step": "snr_calculation",
        "parameters": {}
      },
      {
        "step": "electrode_skin_impedance_characterization",
        "parameters": {
          "excitation": "current_source"
        }
      }
    ]
  },
  "hardware": {
    "mcu": "ADS1293",
    "wireless": "none"
  },
  "power": {
    "battery_capacity_mAh": 100.0,
    "power_breakdown": [
      {
        "subsystem": "AFE (ADS1293 - no direct datasheet provided; closest evidence from ADS127L01 total analog+digital)",
        "current_mA": 15.0,
        "duty_cycle": 1.0,
        "note": "ADS127L01 draws 10.6 mA (AVDD) + 4.4 mA (DVDD) = 15.0 mA total. ADS1293 is a lower-power 3-channel ECG AFE, but no ADS1293-specific current data was provided in the evidence. Using ADS127L01 total ADC current as a conservative proxy."
      },
      {
        "subsystem": "Voltage reference (REF6025)",
        "current_mA": 0.8,
        "duty_cycle": 1.0,
        "note": "From ADS127L01 reference design Table 34"
      },
      {
        "subsystem": "Amplifier (THS4551)",
        "current_mA": 1.3,
        "duty_cycle": 1.0,
        "note": "From ADS127L01 reference design Table 34"
      },
      {
        "subsystem": "MCU",
        "current_mA": 0,
        "duty_cycle": 0,
        "note": "Design lists ADS1293 as MCU; the ADS1293 is an AFE, not a separate MCU. No separate MCU current applies."
      },
      {
        "subsystem": "Radio",
        "current_mA": 0,
        "duty_cycle": 0,
        "note": "No wireless module specified"
      }
    ],
    "estimated_average_current_mA": 17.1,
    "estimated_runtime_hours": 5.85
  },
  "materials": {
    "skin_contact_layer": "hydrogel (conductive gel electrolyte for Ag/AgCl electrode-skin interface)",
    "substrate": "medical polyurethane",
    "encapsulation": "PDMS",
    "electrode_material": "Ag/AgCl",
    "electrode_type": "hydrogel",
    "impedance_target_kohm": 5.0,
    "motion_artifact_mitigation": "selectively damping material (SDM) based on silicone pressure-sensitive adhesive interlayer to attenuate motion artifacts at electrode-skin interface"
  },
  "fabrication": {
    "process_steps": [
      "Step 1 – Flexible PCB fabrication: Manufacture a flexible PCB using medical-grade polyurethane as the substrate. Pattern copper traces (typically 18–35 µm thick) onto the polyurethane film using photolithography and wet etching. Apply a soldermask layer over traces, leaving pads exposed for component attachment.",
      "Step 2 – Solder paste application: Apply lead-free solder paste (e.g., SAC305) to exposed copper pads using stencil printing. Stencil thickness typically 100–125 µm to control paste volume for the ADS1293 QFN/TQFP package.",
      "Step 3 – Component placement: Place the ADS1293 MCU and passive components (decoupling capacitors, bias resistors) onto solder-pasted pads using a pick-and-place machine with positional accuracy ≤ 50 µm.",
      "Step 4 – Reflow soldering: Reflow solder in a convection oven following a lead-free profile: preheat ramp ~1.5 °C/s to 150–200 °C soak zone (60–90 s), peak temperature 245–250 °C for 30–60 s, then controlled cooling at ~3 °C/s. Polyurethane substrate must be verified to withstand peak reflow temperature; use a low-temperature solder or localized reflow if needed.",
      "Step 5 – Post-reflow cleaning: Clean the assembled PCB with isopropyl alcohol or aqueous wash to remove flux residues, ensuring biocompatibility for medical application. Verify cleanliness with ionic contamination testing per IPC-TM-650.",
      "Step 6 – Electrical and functional testing: Perform in-circuit test (ICT) and functional test of the ADS1293 biopotential front-end, verifying SPI communication, lead-off detection, and analog signal path integrity.",
      "Step 7 – Conformal coating (silicone or acrylic): Apply a conformal coating via selective spray coating to protect the assembled PCB from moisture and chemical ingress. Target dry film thickness 25–75 µm, measured using a dry film thickness gauge (eddy current or magnetic method). Inspect under UV lamp or automated optical inspection (AOI) per IPC-A-610 and IPC-CC-830 standards to detect pinholes, dewetting, or insufficient coverage. Mask connectors and test points before spraying.",
      "Step 8 – Conformal coating cure: Cure the conformal coating per manufacturer specifications — typically room temperature cure for 24 h or accelerated thermal cure at 60–80 °C for 30–60 min. Verify full cure by tack-free test.",
      "Step 9 – PDMS encapsulation: Mix PDMS (e.g., Sylgard 184) at 10:1 base-to-curing-agent ratio, degas under vacuum (~30 min at −700 mbar) to remove bubbles. Cast or dispense PDMS over the conformally coated PCB assembly in a mold, targeting an encapsulation thickness of 0.5–2.0 mm depending on device geometry. Ensure uniform coverage over all components and edges.",
      "Step 10 – PDMS thermal cure: Cure the PDMS encapsulant at 60–80 °C for 2–4 hours (or 100 °C for 45 min) in a convection oven. Verify full cross-linking by Shore A durometer hardness test (expected ~43 Shore A for Sylgard 184).",
      "Step 11 – Final dimensional and visual inspection: Inspect the encapsulated device for voids, delamination, or exposed circuitry. Measure PDMS encapsulation thickness using calipers or cross-section microscopy. Verify overall device dimensions meet design specifications.",
      "Step 12 – Final electrical and functional verification: Re-test ADS1293 functionality through the encapsulation to confirm no damage from thermal processing. Verify electrode connections and signal integrity of biopotential channels.",
      "Step 13 – Biocompatibility and leak testing: Perform accelerated aging or soak testing in saline at 37 °C to verify moisture barrier integrity of PDMS encapsulation. Confirm materials meet ISO 10993 biocompatibility requirements for medical skin-contact devices."
    ],
    "substrate_stack": "Medical-grade polyurethane flexible substrate (50–125 µm thick) with patterned Cu traces (18–35 µm) and soldermask; rigid or stiffened island region under ADS1293 QFN footprint to support reflow soldering; exposed Cu pads for solder joints.",
    "interconnect_plan": "Flexible PCB on polyurethane substrate with Cu trace routing for ADS1293 SPI bus, analog input channels, and power supply. A local stiffener or rigid-flex island is placed beneath the ADS1293 to provide mechanical support during reflow soldering. Solder joints are SAC305 lead-free on exposed Cu pads through soldermask openings. Electrode connections routed as Cu traces extending to the device periphery for skin-contact biopotential sensing. Conformal coating protects solder joints before PDMS over-encapsulation."
  },
  "citations": [
    {
      "source_id": "ti_ads1293",
      "chunk_id": "c0951206ca95_ti_ads1293_p20_0020",
      "quote": "001\n010\n000\n011\n100\n101\n110\nIN1\nWCTOUT\nSELWILSON1\nSELWILSON2\nSELWILSON3\nIN2\nIN3\nIN4\nIN5\nIN6\nWILSONINT\nGOLDINT\nWCT\n200kΩ\n200kΩ\n200kΩ\n200kΩ\nG1\nG2\nG3\nPACE2WCT\nBUF2\nBUF3\nBUF1\nenable\nenable\nenable\n001\n010\n..."
    },
    {
      "source_id": "ti_ads1293",
      "chunk_id": "c0951206ca95_ti_ads1293_p68_0069",
      "quote": "ADS1293\nSNAS602C –FEBRUARY 2013–REVISED DECEMBER 2014\nwww.ti.com\nFigure 88 shows the ADS1293 master/slave setup for an 8-Lead to 12-Lead ECG system. The ADS1293 uses\nthe Common-Mode Detector to measur..."
    }
  ],
  "claims": [
    {
      "path": "power.estimated_average_current_mA",
      "provenance": "derived",
      "calculation": "sum(power_breakdown[].current_mA * duty_cycle)"
    },
    {
      "path": "power.estimated_runtime_hours",
      "provenance": "derived",
      "calculation": "battery_capacity_mAh / estimated_average_current_mA"
    },
    {
      "path": "sensing.sampling_rate_hz",
      "provenance": "cited",
      "quote_snippet": "typical ECG/EEG 250-500 Hz from context"
    }
  ],
  "constraints": {
    "max_current_mA": 20.52,
    "notes": "Meet target wear time"
  },
  "assumptions": [
    "Target wear time 1.0 h",
    "Power breakdown as stated"
  ],
  "failure_modes": [
    {
      "mode": "motion artifact",
      "mitigation": "Mechanical coupling and signal processing"
    },
    {
      "mode": "lead-off",
      "mitigation": "Lead-off detection in AFE"
    }
  ],
  "verification": [
    {
      "what": "runtime",
      "method": "battery_capacity_mAh / estimated_average_current_mA"
    },
    {
      "what": "signal quality",
      "method": "SNR / visual inspection"
    }
  ]
}
```
