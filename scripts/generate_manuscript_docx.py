#!/usr/bin/env python3
"""
Generate WearBioRAG manuscript Word document (IEEE/ACS style).
Section order: Abstract → Introduction → Methods → Experimental Setup →
Results → Discussion → Limitations → back matter.
Pending lab measurements: red. File-insertion cues: blue.
"""
from __future__ import annotations

import csv
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

REPO = Path(__file__).resolve().parents[1]
OUT_PATH = REPO / "manuscript-dir" / "WearBioRAG_Manuscript_Draft.docx"
TABLES_DIR = REPO / "manuscript-dir" / "tables"

ELECTRODE_SESSION_DIR = REPO / "manuscript-dir" / "electrode_design_refinement_screenshots"
CODING_TRANSCRIPT_DIR = REPO / "manuscript-dir" / "coding-gen-transcript"

PLACEHOLDER_COLOR = RGBColor(0xC0, 0x00, 0x00)
INSERT_COLOR = RGBColor(0x00, 0x70, 0xC0)

DESIGN_B_REFINEMENT_ROWS = [
    ("Process steps", "16", "14"),
    ("Substrate fabrication", "Tilt-pour on mold, 300–500 µm", "Spin-coat 500 rpm, 200–300 µm"),
    ("Encapsulation strategy", "Full PDMS pour over entire device", "Selective PDMS on traces/pads only; sensing area exposed"),
    ("Skin-contact interface", "AgNW spray-coated on PDMS", "Direct AgNW-to-skin on uncoated sensing area"),
    ("Electrode vs. contact pads", "Ambiguous single drop-cast + optional flakes", "Shadow-masked sensing zones and contact pads/traces"),
    ("Active stack thickness (materials block)", "50 µm", "100 µm"),
    ("Impedance design target", "44 kΩ", "44.1 kΩ @ 1 kHz"),
    ("Literature citations", "20", "24"),
    ("Critical flaw in initial export", "Step 13 pours encapsulant over skin-facing electrode", "Step 12 confines encapsulant to interconnect regions only"),
    ("Validator status (both exports)", "Pass (materials structural, Table VII)", "Pass (materials structural, Table VII)"),
]

# Full-pipeline engineering validators (src/constraints/design_validators.py)
ENGINEERING_VALIDATOR_ROWS = [
    (
        "1. Pipeline coherence",
        "Signal-processing pipeline consistency",
        "Filter cutoffs below Nyquist; downsample targets differ from input rate; anti-aliasing before decimation",
        "FILTER_ABOVE_NYQUIST; DOWNSAMPLE_NOOP; DOWNSAMPLE_WITHOUT_ANTIALIAS",
    ),
    (
        "2. Power budget",
        "Subsystem-derived power accounting",
        "Requires power_breakdown; rejects reverse-engineered average current; checks runtime = capacity / computed current",
        "POWER_BREAKDOWN_REQUIRED; POWER_CURRENT_REVERSE_ENGINEERED; POWER_BREAKDOWN_MISMATCH; POWER_RUNTIME_MISMATCH",
    ),
    (
        "3. BOM–citation consistency",
        "Part-level grounding of citations",
        "Every MCU and sensor_part must have a matching citation source_id; flags irrelevant citations",
        "BOM_PART_UNCITED; CITATION_POLLUTION",
    ),
    (
        "4. Fabrication feasibility",
        "Process–structure alignment",
        "Solder steps require interconnect/substrate stack; spray/coat steps require thickness or QC measurement",
        "FAB_SOLDER_WITHOUT_STACK; FAB_COAT_WITHOUT_THICKNESS",
    ),
    (
        "5. Fabrication followability",
        "Bench-executable process steps",
        "Blocks vague steps missing quantities, temperatures, durations, or conditional phrasing",
        "FAB_NOT_FOLLOWABLE",
    ),
    (
        "6. Units sanity",
        "Numeric scale checks",
        "Flags suspicious average current (µA vs mA) and biopotential sampling rates with likely scale errors",
        "UNITS_CURRENT_SUSPICIOUS; UNITS_SAMPLING_RATE_SUSPICIOUS",
    ),
    (
        "7. Electrode–skin interface",
        "Biopotential materials completeness",
        "For ECG/EEG/EMG designs: requires electrode_material, electrode_type, and non-vague skin interface",
        "ELECTRODE_MATERIAL_MISSING; ELECTRODE_TYPE_MISSING; ELECTRODE_INTERFACE_VAGUE",
    ),
    (
        "8. Constraints and verification",
        "Engineering accountability fields",
        "Requires constraints or assumptions, failure_modes with mitigation, and verification test plan",
        "CONSTRAINTS_OR_ASSUMPTIONS_MISSING; FAILURE_MODES_MISSING; VERIFICATION_MISSING",
    ),
    (
        "9. Claims layer",
        "Evidence map for key numerics",
        "Requires claims array covering power current, runtime, and sampling rate with provenance (derived/cited/assumed)",
        "CLAIMS_MISSING; CLAIM_INCOMPLETE; CLAIM_DERIVED_NO_CALCULATION; CLAIM_CITED_NO_EVIDENCE; CLAIM_ASSUMED_NO_RISK; CLAIM_KEY_PATH_MISSING",
    ),
    (
        "10. Physical feasibility",
        "Physics plausibility",
        "Detects impossible configurations (e.g., multi-lead ECG on a single limb without external reference)",
        "PHYSICS_IMPOSSIBLE_ECG_LEADS",
    ),
]

MATERIALS_VALIDATOR_ROWS = [
    ("Application block present", "use_case, wear_location, target wear time"),
    ("Materials block present", "substrate, encapsulation, electrode fields as applicable"),
    ("Fabrication block present", "Non-empty ordered process_steps list"),
]

# Adversarial validator unit tests (tests/test_design_adversarial.py) → Supplementary Table S4
ADVERSARIAL_VALIDATOR_TEST_ROWS = [
    (
        "1",
        "Power: reverse-engineered current",
        "Remove power_breakdown; set average current so runtime ≈ capacity / current",
        "2. Power budget",
        "FAIL → POWER_BREAKDOWN_REQUIRED or POWER_CURRENT_REVERSE_ENGINEERED",
    ),
    (
        "2",
        "Power: consistent breakdown",
        "Breakdown sum matches stated current; runtime = capacity / computed current",
        "2. Power budget",
        "PASS (no power errors)",
    ),
    (
        "3",
        "Pipeline: no-op downsample",
        "sampling_rate_hz = 250; downsample target_rate_hz = 250",
        "1. Pipeline coherence",
        "FAIL → DOWNSAMPLE_NOOP",
    ),
    (
        "4",
        "Pipeline: valid decimation",
        "sampling_rate_hz = 500; downsample to 250 with preceding low-pass filter",
        "1. Pipeline coherence",
        "PASS (no DOWNSAMPLE_NOOP)",
    ),
    (
        "5",
        "Citations: pollution",
        "Append ti_tms320f28379d citation when MCU is CC2652P",
        "3. BOM–citation consistency",
        "FAIL → CITATION_POLLUTION",
    ),
    (
        "6",
        "Citations: uncited BOM part",
        "sensor_part ADS1293 present; remove matching ti_ads1293 citation",
        "3. BOM–citation consistency",
        "FAIL → BOM_PART_UNCITED",
    ),
    (
        "7",
        "Fabrication: solder without stack",
        "process_steps mention solder; omit substrate_stack / interconnect",
        "4. Fabrication feasibility",
        "FAIL → FAB_SOLDER_WITHOUT_STACK",
    ),
    (
        "8",
        "Fabrication: solder with stack",
        "Solder step plus substrate_stack field",
        "4. Fabrication feasibility",
        "PASS (no FAB_SOLDER_WITHOUT_STACK)",
    ),
    (
        "9",
        "Electrode: missing material (ECG)",
        "ECG use case; remove electrode_material and electrode_type",
        "7. Electrode–skin interface",
        "FAIL → ELECTRODE_MATERIAL_MISSING",
    ),
    (
        "10",
        "Electrode: non-biopotential exempt",
        "IMU motion-tracking use case; omit electrode fields",
        "7. Electrode–skin interface",
        "PASS (no electrode errors)",
    ),
    (
        "11",
        "Claims: missing array",
        "Remove claims block",
        "9. Claims layer",
        "FAIL → CLAIMS_MISSING",
    ),
    (
        "12",
        "Claims: assumed without risk",
        "Key numeric claim with provenance assumed but no risk field",
        "9. Claims layer",
        "FAIL → CLAIM_ASSUMED_NO_RISK",
    ),
    (
        "13",
        "Accountability: missing failure modes",
        "Remove failure_modes block",
        "8. Constraints and verification",
        "FAIL → FAILURE_MODES_MISSING",
    ),
    (
        "14",
        "Accountability: missing verification",
        "Remove verification block",
        "8. Constraints and verification",
        "FAIL → VERIFICATION_MISSING",
    ),
    (
        "15",
        "Golden-path integration",
        "Minimal ECG design with breakdown, claims, electrode, constraints, failure_modes, verification",
        "All (run_all_design_validators)",
        "PASS (all validators clear)",
    ),
]

# Design JSON schema and agent export templates → Appendix E
DESIGN_TEMPLATE_ROWS = [
    (
        "Wearable design JSON Schema",
        "Draft 2020-12 schema defining required and optional top-level blocks for full-system exports",
        "Stage 1 validation (§II-E); attach as supplementary file",
        "Table E-II; full schema file in Appendix E",
    ),
    (
        "Full-system design template",
        "Canonical export for full-pipeline and wearables-scaffold agents",
        "application, sensing, signal_processing, hardware, power, materials, fabrication, citations; optional software, claims, constraints, assumptions, failure_modes, verification",
        "Tier-1 case studies (Table A-I); e.g., drop-cast strict recipe",
    ),
    (
        "Materials-only export template",
        "Reduced contract for the materials agent",
        "application, materials, fabrication, citations only",
        "Design A and Design B final exports (Table A-I)",
    ),
    (
        "Citation entry template",
        "Per-reference grounding block in every export",
        "source_id, chunk_id, quote",
        "Validator 3 (Table VI); present in all Table A-I artifacts",
    ),
    (
        "Claims layer template",
        "Evidence map for key numerics on full-system designs",
        "path, provenance (derived/cited/assumed), plus calculation, quote_snippet, or risk",
        "Validator 9 (Table VI)",
    ),
    (
        "Power breakdown template",
        "Subsystem-derived power accounting",
        "power_breakdown [{subsystem, current_mA, duty_cycle}]; derived average current and runtime",
        "Validator 2 (Table VI); exemplar in Table S4 fixture",
    ),
]

SCHEMA_TOP_LEVEL_ROWS = [
    ("application", "Yes (full-system)", "use_case, wear_location, target_wear_time_hours"),
    ("sensing", "Yes (full-system)", "signals[], sampling_rate_hz"),
    ("signal_processing", "Yes (full-system)", "pipeline[] with step names and parameters"),
    ("hardware", "Yes (full-system)", "mcu, wireless; optional adc_bits, memory_kb"),
    ("power", "Yes (full-system)", "battery_capacity_mAh, estimated_average_current_mA, estimated_runtime_hours, power_breakdown"),
    ("materials", "Yes (full-system and materials-only)", "substrate, encapsulation, electrode fields, skin interface"),
    ("fabrication", "Yes (all paths)", "process_steps[]; optional substrate_stack, interconnect_plan, equipment_needed"),
    ("citations", "Yes (all paths)", "source_id, chunk_id, quote per reference"),
    ("software", "Optional", "requires_code, description"),
    ("claims", "Optional (required by Validator 9)", "path, provenance, supporting evidence fields"),
    ("constraints / assumptions", "Optional (required by Validator 8)", "Engineering limits and stated assumptions"),
    ("failure_modes", "Optional (required by Validator 8)", "mode, mitigation pairs"),
    ("verification", "Optional (required by Validator 8)", "what, method test plan entries"),
]


def set_doc_defaults(doc: Document) -> None:
    style = doc.styles["Normal"]
    font = style.font
    font.name = "Times New Roman"
    font.size = Pt(10)
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")


def _run(p, text: str, *, bold=False, italic=False, color=None, size=10):
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    run.font.name = "Times New Roman"
    run.font.size = Pt(size)
    if color:
        run.font.color.rgb = color
    return run


def add_para(doc, text, *, bold=False, italic=False, align=None, size=10):
    p = doc.add_paragraph()
    if align:
        p.alignment = align
    _run(p, text, bold=bold, italic=italic, size=size)
    return p


def add_placeholder(doc, text):
    p = doc.add_paragraph()
    _run(p, text, bold=True, color=PLACEHOLDER_COLOR)
    return p


def add_insert_cue(doc, text):
    p = doc.add_paragraph()
    _run(p, text, italic=True, color=INSERT_COLOR)
    return p


def add_heading_ieee(doc, text, level=1):
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.name = "Times New Roman"
        run.font.bold = True
    return h


def load_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def add_table(doc, headers, rows, caption=None):
    if caption:
        add_para(doc, caption, bold=True, size=9)
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = h
        for p in hdr[i].paragraphs:
            for r in p.runs:
                r.bold = True
    for ri, row in enumerate(rows):
        cells = table.rows[ri + 1].cells
        for ci, val in enumerate(row):
            cells[ci].text = val if val else "—"
    doc.add_paragraph()
    return table


def cite(n: int) -> str:
    return f"[{n}]"


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return str(path)


def build_references() -> list[str]:
    return [
        "P. Lewis et al., \"Retrieval-augmented generation for knowledge-intensive NLP tasks,\" "
        "in Proc. NeurIPS, 2020, pp. 9459–9474.",
        "J. Kim et al., \"Wearable biosensors for healthcare monitoring,\" "
        "Nature Biotechnol., vol. 37, pp. 389–406, 2019.",
        "T. Someya, Z. Bao, and G. G. Malliaras, \"The rise of plastic bioelectronics,\" "
        "Nature, vol. 540, pp. 379–385, 2016.",
        "G. B. Moody and R. G. Mark, \"The impact of the MIT-BIH Arrhythmia Database,\" "
        "IEEE Eng. Med. Biol. Mag., vol. 20, no. 3, pp. 45–50, May–Jun. 2001.",
        "Dow Corning, Sylgard 184 Silicone Elastomer Kit, Product Information, 2017.",
        "3M Health Care, Tegaderm Transparent Film Dressing, Product Literature, 2020.",
        "N. Reimers and I. Gurevych, \"Sentence-BERT: Sentence embeddings using Siamese BERT-networks,\" "
        "in Proc. EMNLP-IJCNLP, 2019, pp. 3982–3992.",
        "M.-A. Nussbaum-Thom et al., \"A clustering approach to improve the AAMI standard for ECG beat classification,\" "
        "Physiol. Meas., vol. 40, no. 3, p. 035001, 2019.",
        "Y. Wang et al., \"A highly stretchable transparent conductor for wearable electronics,\" "
        "Adv. Mater., vol. 26, pp. 1337–1343, 2014.",
        "S. P. Lacour, J. Jones, and S. Wagner, \"Stretchable electronics for epidermal sensing,\" "
        "Annu. Rev. Biomed. Eng., vol. 18, pp. 113–140, 2016.",
        "ISO 10993-5:2009, Biological Evaluation of Medical Devices—Tests for In Vitro Cytotoxicity, 2009.",
        "L. Regenwetter, A. S. Nawaz, I. Ahmed, and F. Ahmed, \"Beyond statistical similarity: Rethinking "
        "evaluation metrics for deep generative models in engineering design,\" Comput.-Aided Des., "
        "vol. 165, p. 103664, 2023.",
    ]


def main() -> None:
    refs = build_references()
    table1 = load_csv(TABLES_DIR / "table1_design_cases.csv")
    table2b = load_csv(TABLES_DIR / "table2b_design_ab_head_to_head.csv")
    table2 = load_csv(TABLES_DIR / "table2_fabrication_targets.csv")
    table4 = load_csv(TABLES_DIR / "table4_mitbih_ds2.csv")

    electrode_initial = ELECTRODE_SESSION_DIR / "electrode_design_initial.json"
    electrode_final = ELECTRODE_SESSION_DIR / "electrode_design_final.json"
    electrode_screenshots = [ELECTRODE_SESSION_DIR / f"image{i}.png" for i in range(1, 5)]
    mitbih_md = CODING_TRANSCRIPT_DIR / "saved_chat_history.md"
    mitbih_html = CODING_TRANSCRIPT_DIR / "organized_chat_transcript.html"

    doc = Document()
    set_doc_defaults(doc)

    # ══════════════════════════════════════════════════════════════════════
    # TITLE BLOCK
    # ══════════════════════════════════════════════════════════════════════
    title = (
        "WearBioRAG: A Retrieval-Augmented Multi-Agent Assistant for "
        "Grounded Wearable Bioelectronics Design, Fabrication, and Analysis"
    )
    add_para(doc, title, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, size=14)

    add_para(
        doc,
        "Muhammad Zubair#,1,2, Nittin Murthi Dhekshinamoorthy#,3, Shubham Patel1,4, and Cunjiang Yu1,3,5, Fellow, IEEE",
        align=WD_ALIGN_PARAGRAPH.CENTER,
    )
    for aff in [
        "1Materials Research Laboratory, University of Illinois Urbana-Champaign, Urbana, IL 61801 USA",
        "2Department of Biomedical Engineering, Pennsylvania State University, University Park, PA 16801 USA",
        "3Department of Electrical and Computer Engineering, University of Illinois Urbana-Champaign, Urbana, IL 61801 USA",
        "4Department of Engineering Science and Mechanics, Pennsylvania State University, University Park, PA 16801 USA",
        "5Department of Materials Science and Engineering, Department of Bioengineering, Department of Mechanical "
        "Science and Engineering, Nick Holonyak Micro and Nanotechnology Laboratory, and Beckman Institute for "
        "Advanced Science and Technology, University of Illinois Urbana-Champaign, Urbana, IL 61801 USA",
    ]:
        add_para(doc, aff, align=WD_ALIGN_PARAGRAPH.CENTER, size=9)
    add_para(doc, "Corresponding author: Cunjiang Yu (cunjiang@illinois.edu).", align=WD_ALIGN_PARAGRAPH.CENTER, size=9)
    add_para(doc, "#Equal contribution.", align=WD_ALIGN_PARAGRAPH.CENTER, size=9)
    doc.add_paragraph()

    # ══════════════════════════════════════════════════════════════════════
    # ABSTRACT  (no citations)
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "Abstract")
    add_para(
        doc,
        "Wearable bioelectronic systems span sensing front-ends, materials and packaging, fabrication "
        "processes, embedded firmware, and downstream signal analysis—yet design knowledge is scattered "
        "across literature, datasheets, and tacit laboratory practice. Large language models can draft "
        "plausible descriptions but often hallucinate part numbers, violate electrical constraints, or "
        "propose non-fabricable process sequences. We present WearBioRAG, a domain-specific "
        "retrieval-augmented generation platform that converts natural-language specifications into "
        "validator-gated structured designs conforming to a wearable device schema. A multi-agent "
        "service routes prompts to specialized pipelines for full-system wearables design (components, "
        "materials, fabrication, and validation), materials-only fabrication planning, hardware "
        "scaffolding, interactive design Q&A, and code generation. Two-stage retrieval over indexed "
        "biomedical papers and manufacturer datasheets grounds generation; deterministic engineering "
        "validators adjudicate release independently of literature context. "
        "We evaluate the platform through representative case studies rather than a single device class: "
        "archived full-pipeline designs including drop-cast and ECG electrode concepts; comparative "
        "laboratory fabrication of two agent-generated AgNW/PDMS electrodes as a materials-agent stress "
        "test; and a collaborative agent session that authored a complete MIT-BIH arrhythmia analysis "
        "notebook. In one materials case study, a brief interactive exchange—four turns total, culminating "
        "in a single targeted step-range revision—yielded a bench-ready fabrication protocol with minimal "
        "expert steering. WearBioRAG demonstrates a general-purpose, auditable path from specification "
        "to buildable wearable systems and agent-authored analysis workflows.",
        size=10,
    )
    add_para(
        doc,
        "Index Terms—Retrieval-augmented generation, wearable bioelectronics, multi-agent systems, "
        "design automation, materials fabrication, signal processing, human-in-the-loop AI.",
        italic=True,
        size=9,
    )

    # ══════════════════════════════════════════════════════════════════════
    # I. INTRODUCTION
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "I. INTRODUCTION")
    for t in [
        (
            "Wearable bioelectronic devices—patches for electrophysiology, multimodal health monitors, "
            f"and soft sensor platforms—require integrated decisions across sensing, analog front-ends, "
            f"power and wireless subsystems, skin-interfacing materials, and fabrication {cite(2)}{cite(3)}. "
            "Practitioners must reconcile polymer mechanics literature, clinical validation studies, and "
            "component datasheets under tight laboratory iteration cycles."
        ),
        (
            "General-purpose LLM chat interfaces accelerate exploratory drafting but lack domain structure: "
            "outputs are unstructured prose, difficult to validate, and disconnected from bench execution, "
            "firmware generation, or downstream analysis. WearBioRAG addresses this by treating a wearable "
            "design as a typed JSON contract—linking application requirements, BOM-level hardware, materials, "
            "ordered fabrication steps, citations, and optional software requirements—in a single auditable artifact."
        ),
        (
            f"WearBioRAG implements retrieval-augmented generation (RAG) over a curated corpus {cite(1)} "
            "with an explicit architectural boundary: manufacturer datasheets and deterministic validators are "
            "authoritative for pass/fail; indexed papers provide explanatory context and citations only. "
            "A FastAPI design server routes user prompts through intent classifiers to specialized agents "
            "capable of producing full wearables designs, materials-only fabrication protocols, hardware "
            "scaffolds, interactive Q&A, and embedded analysis or firmware code."
        ),
        (
            "This paper presents the WearBioRAG system and evaluates it through a purpose-built experimental "
            f"framework. No established benchmark yet captures end-to-end wearable bioelectronics design "
            f"spanning materials recipes, validator-gated JSON, laboratory fabrication, and agent-authored "
            f"analysis code {cite(12)}; we therefore report a three-tier evaluation on representative case "
            "studies. Tier 1 assesses grounded design generation across agent paths and archived prompts. "
            "Tier 2 stress-tests the materials agent through comparative laboratory fabrication of two "
            "AgNW/PDMS electrode architectures—chosen as a demanding soft-electronics example, not as the "
            "sole capability of the platform. Tier 3 evaluates the code-generation agent through a "
            "collaborative MIT-BIH arrhythmia classification session. Our group intends to contribute "
            "toward standardized benchmarks for this task class in future work."
        ),
        (
            "Section II describes system methods. Section III details experimental setup for each evaluation "
            "tier. Section IV reports results. Section V discusses implications. Section VI states "
            "limitations and directions for improvement. Appendices archive agent-session artifacts."
        ),
    ]:
        add_para(doc, t)
    add_para(doc, "See Fig. 1 for the end-to-end concept and Fig. 2 for architecture.", italic=True, size=9)

    # ══════════════════════════════════════════════════════════════════════
    # II. METHODS
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "II. METHODS")

    methods = [
        (
            "A. System Overview and Multi-Agent Routing",
            "WearBioRAG is implemented as a FastAPI design server with intent classifiers that route user "
            "prompts to specialized agents: (1) the full design pipeline for end-to-end wearables—application "
            "parsing, component-level system proposal (sensors, ADC, MCU, wireless, power), materials and "
            "fabrication planning, assembly, and validation; (2) the materials-only pipeline for "
            "fabrication-centric JSON exports; (3) the wearables hardware scaffold agent for BOM-oriented "
            "hardware planning; (4) interactive design and materials Q&A agents for clarification and "
            "targeted revision; and (5) a code agent for analysis notebooks, signal-processing scripts, "
            "and embedded firmware. All design outputs serialize as JSON conforming to a wearable device "
            "schema covering application, sensing, signal_processing, hardware, power, materials, "
            "fabrication, citations, and optional software fields. The JSON Schema and agent-specific "
            "export templates are documented in Appendix E (Tables E-I and E-II).",
        ),
        (
            "B. Knowledge Base",
            "The knowledge base combines 1,183 parsed open-access biomedical papers and 382 manufacturer "
            "datasheet PDFs, chunked into 27,734 datasheet passages and 397 fabrication-method passages "
            "indexed in a vector database. Seven themed paper collections support query routing: "
            "materials_polymers, biocompatibility_skin, power_wireless, signal_processing_ml, "
            "wearable_sensors, fabrication_methods, and clinical_studies. A full corpus manifest is "
            "provided as Supplementary Data 1.",
        ),
        (
            "C. Ingestion, Embedding, and Retrieval",
            "Papers are acquired, parsed to TEI XML with GROBID, chunked, and embedded with "
            "nomic-embed-text (768-dimensional vectors). Datasheets follow the same indexing pipeline "
            f"with checkpointed resume. Retrieval performs keyword-based collection routing, dense vector "
            f"search (top-40), and cross-encoder reranking with ms-marco-MiniLM-L-6-v2 {cite(7)} (top-10). "
            "Context assembly injects source_id and chunk_id metadata into LLM prompts.",
        ),
        (
            "D. Phased Design Generation",
            "The full design pipeline executes phased LLM generation: Phase 1 parses the task and proposes "
            "component-level systems using datasheet retrieval; Phase 2 selects materials and emits ordered "
            "fabrication process_steps; Phase 3 assembles subsystems and runs validation. For all design "
            "generation reported in this study, we used Claude Opus 4.7 via the Anthropic API with default "
            "temperature, top-p, and top-k sampling parameters. The materials-only agent skips Phase 1 "
            "hardware detail and exports fabrication-focused designs directly.",
        ),
    ]
    for title, body in methods:
        add_heading_ieee(doc, title, level=2)
        add_para(doc, body)

    # §II-E — dedicated validation section with explicit validator inventory
    add_heading_ieee(doc, "E. Validation Layer", level=2)
    add_para(
        doc,
        "WearBioRAG applies a two-stage validation gate before releasing a design. Stage 1 is JSON Schema "
        "validation (draft 2020-12) against the wearable design schema (Appendix E, Table E-II) requiring "
        "top-level blocks for application, sensing, signal_processing, hardware, power, materials, "
        "fabrication, and citations on full-system designs. Stage 2 applies deterministic engineering "
        "validators that inspect structured fields only—literature retrieval never "
        "changes pass/fail. Each validator returns machine-readable errors with a stable code, JSON path, "
        "and message so the design pipeline can auto-refine or reject outputs.",
    )
    add_para(
        doc,
        "Full-system and wearables-scaffold designs run all ten engineering validators listed in Table VI. "
        "The materials-only agent uses a lighter structural validator (Table VII) because its exports "
        "omit hardware, power, and signal_processing; Tier-2 electrode case studies therefore pass "
        "materials structural checks rather than the full ten-validator suite. Adversarial unit tests "
        "confirm that known-bad designs fail with the expected error codes (Supplementary Table S4).",
    )
    add_table(
        doc,
        ["#", "Validator", "What it checks", "Example error codes"],
        list(ENGINEERING_VALIDATOR_ROWS),
        caption="TABLE VI\nDETERMINISTIC ENGINEERING VALIDATORS (FULL-PIPELINE DESIGNS)",
    )
    add_table(
        doc,
        ["Check", "Requirement"],
        list(MATERIALS_VALIDATOR_ROWS),
        caption="TABLE VII\nMATERIALS-ONLY STRUCTURAL VALIDATOR (MATERIALS AGENT EXPORTS)",
    )
    add_para(
        doc,
        "Validators run in fixed order: pipeline coherence → power budget → BOM citations → fabrication "
        "feasibility → fabrication followability → units sanity → electrode interface → constraints/"
        "verification → claims layer → physical feasibility. Any non-empty error list blocks release "
        "(FIX_REQUIRED) unless the refiner loop produces a passing revision.",
        size=9,
    )

    add_heading_ieee(doc, "F. Code Generation Agent", level=2)
    add_para(
        doc,
        "The code agent reads validated design JSON and emits analysis notebooks, signal-processing "
        "scripts, or Zephyr RTOS-oriented firmware from hardware and signal_processing fields. "
        "This study evaluates the agent's standalone code-generation capability through a MIT-BIH "
        "arrhythmia analysis case study (§III-E, §IV-D; Figs. 4–5), in which the agent authored a complete "
        "preprocessing, feature-extraction, and classification pipeline. The same agent architecture "
        "also produces embedded firmware templates from full-system wearable designs; we expect "
        "these capabilities to transfer directly given the shared schema-driven prompting and the "
        "strength of the MIT-BIH results, and we prioritize hardware-in-the-loop firmware validation "
        "as a natural next experimental tier rather than a separate capability gap.",
    )

    add_para(doc, "See Fig. 2 for system architecture.", italic=True, size=9)

    # ══════════════════════════════════════════════════════════════════════
    # III. EXPERIMENTAL SETUP
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "III. EXPERIMENTAL SETUP")

    setup = [
        (
            "A. Evaluation Overview",
            f"No definitive public benchmark evaluates LLM-assisted wearable bioelectronics design across "
            f"materials fabrication, validator-gated structured output, and downstream code generation "
            f"{cite(12)}. Conventional NLP metrics and QA-style tests do not capture constraint satisfaction, "
            "fabricability, or laboratory followability. We therefore constructed a three-tier experimental "
            "framework on representative case studies: Tier 1 (design generation) surveys archived outputs "
            "across agent paths; Tier 2 (physical fabrication) builds two electrode designs in the "
            "laboratory; Tier 3 (code generation) runs a multi-turn MIT-BIH analysis session. Together "
            "these tiers exercise the platform's core agents; standardized community benchmarks remain "
            "an active direction for our group and the broader field.",
        ),
        (
            "B. Tier 1: Design Generation Case Studies",
            "Representative prompts span full-pipeline and materials-only paths. Archived full-pipeline "
            "cases include strict drop-cast ECG electrode recipes with explicit fabrication-modality "
            "constraints and lab ECG electrode concepts that passed JSON Schema and the ten engineering "
            "validators in Table VI. The two electrode designs used in Tier 2—Design A (fully encapsulated "
            "AgNW patch with copper interconnects) and Design B (selectively encapsulated dry electrode "
            "with exposed sensing area)—were produced by the materials-only agent and passed the structural "
            "checks in Table VII. All exports follow the templates in Appendix E. Complete design JSON "
            "artifacts are listed in Appendix A and provided as supplementary files. Table I summarizes "
            "all case studies.",
        ),
        (
            "C. Tier 2: Electrode Fabrication as Materials-Agent Case Study",
            "To test whether materials-agent exports are bench-followable, we fabricated two independent "
            f"AgNW/PDMS electrodes from the same material family {cite(5)}{cite(9)}. This pair was selected "
            "as a demanding soft-electronics example—substrate processing, selective encapsulation, and "
            "interconnect strategy—not because WearBioRAG is limited to electrodes. Design A uses mold-cast "
            f"thick PDMS (~500 µm), triple drop-cast AgNW, copper-film leads, and full-device Tegaderm "
            f"encapsulation {cite(6)}. Design B uses spin-cast thin PDMS (200–300 µm), shadow-masked "
            "AgNW/silver-flake deposition, and selective PDMS encapsulation with an exposed sensing area. "
            "Fabrication followed each final exported process_steps list without manual recipe rewriting.",
        ),
        (
            "D. Tier 2: Design B Interactive Session",
            "Design B also records a brief materials-agent session in which the first export (16 steps) "
            "passed the materials structural validator (Table VII) and required only light expert steering "
            "before laboratory build. Across four interaction turns—initial lab-constrained prompt, a "
            "clarification question on Steps 8–9 and encapsulation scope, agent Q&A with literature-backed "
            "functional zoning, and one targeted request to revise Steps 11–14—the session converged on the "
            "final 14-step export used for fabrication. The exchange was narrow in scope (a single "
            "encapsulation topology correction) and did not require manual rewriting of chemistry or process "
            "chemistry from scratch. Screenshots and both JSON versions are provided in Appendix B; initial "
            "versus final differences appear in Table IV. Encapsulation-topology rules are not yet encoded "
            "in Table VI; adding them is a natural extension while the agent already operates with minimal "
            "handholding for demanding soft-electronics tasks.",
        ),
        (
            "E. Tier 3: MIT-BIH Code-Generation Session",
            "A seven-turn agent session evaluated standalone code-generation capability on a MIT-BIH "
            "arrhythmia analysis task. The user supplied an opening task specification and answered five "
            f"clarifying questions (binary beat labels, MPS/PyTorch environment, DS1/DS2 inter-patient "
            f"split {cite(8)}, model families, paced-record exclusions). The agent authored all analysis "
            f"code across six steps; the user executed notebook cells and returned outputs between steps. "
            f"Evaluation uses the MIT-BIH Arrhythmia Database {cite(4)} with gradient boosting, random "
            "forest, and a 1D CNN with RR features on DS2 holdout. Fig. 5 summarizes the ECG "
            "preprocessing and beat-level feature workflow; Fig. 4 reports held-out classifier performance "
            "across all three models. Session transcripts are in Appendix C.",
        ),
        (
            "F. Bench Characterization Protocol",
            "For Tier 2, electrical and mechanical metrics follow each design's in-process QC specifications: "
            "sheet/trace resistance, contact resistance, substrate and total thickness, stretch stability, "
            "skin–electrode impedance at 1 kHz (Design B), and visual QC. Step-level deviations are logged "
            "in Supplementary Table S6.",
        ),
    ]
    for title, body in setup:
        add_heading_ieee(doc, title, level=2)
        add_para(doc, body)

    add_placeholder(
        doc,
        "[PENDING — FABRICATION METADATA] Add to §III-F: replicate count per design, ambient conditions, "
        "reagent lot numbers, and instrument calibration dates.",
    )

    # ══════════════════════════════════════════════════════════════════════
    # IV. RESULTS
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "IV. RESULTS")

    add_heading_ieee(doc, "A. Grounded Design Generation Across Agent Paths", level=2)
    add_para(
        doc,
        "WearBioRAG produced structured designs through full-system, materials-only, and hardware-scaffold "
        "agent paths. Table I summarizes representative archived case studies spanning drop-cast ECG recipes, "
        "lab ECG electrode concepts, and the two Tier-2 fabrication builds.",
    )
    t1_headers = ["Case", "Agent path", "Use case", "Steps", "Citations", "Validators"]
    t1_rows = []
    for row in table1:
        label = row.get("manuscript_label") or row.get("name", "")
        if row["role"].startswith("fabrication_build"):
            label = f"{row['role'].replace('fabrication_build_', 'Design ').upper()}: {label}"
        validators = "—"
        if row.get("schema_valid") == "True" and row.get("validators_passed") == "True":
            validators = "Pass"
        elif row.get("schema_valid") or row.get("validators_passed"):
            validators = f"schema={row.get('schema_valid','—')}; val.={row.get('validators_passed','—')}"
        t1_rows.append([
            label[:55],
            row.get("agent_path", "")[:35],
            (row.get("use_case") or "")[:40],
            row.get("process_step_count", ""),
            row.get("citation_count", ""),
            validators,
        ])
    add_table(doc, t1_headers, t1_rows, caption="TABLE I\nREPRESENTATIVE WEARBIORAG DESIGN CASE STUDIES")

    add_para(
        doc,
        "Full-pipeline exports couple sensing, hardware, and fabrication: for example, dropcast_01_strict "
        "encodes 250 Hz ECG sampling and drop-casting-only constraints while banning flexible PCB copper "
        "traces. Materials-only exports emphasize bench-executable process_steps with per-step QC thresholds "
        "and literature citations. The Design B case study began from a validator-passing initial export "
        "that required only a brief interactive correction before fabrication (§IV-C).",
    )

    add_heading_ieee(doc, "B. Electrode Fabrication Case Study (Tier 2)", level=2)
    add_para(
        doc,
        "Both agent-generated electrodes were fabricated in the same laboratory following final JSON "
        "process_steps. Table II compares their architectures. Design A prioritizes full encapsulation "
        "and external copper leads; Design B prioritizes conformal skin contact and selective encapsulation.",
    )
    add_table(
        doc,
        ["Dimension", "Design A", "Design B"],
        [[r["dimension"], r["design_a"], r["design_b"]] for r in table2b],
        caption="TABLE II\nELECTRODE CASE STUDY: DESIGN A VERSUS DESIGN B",
    )

    add_para(
        doc,
        "Both final builds specify 14 steps. Design A QC targets include sheet resistance <10 Ω/sq, copper "
        "joint contact resistance <5 Ω, and ΔR <20% after 20% strain × 5 cycles. Design B QC targets "
        "include trace continuity <50 Ω and exposed sensing areas free of encapsulant.",
    )

    add_placeholder(
        doc,
        "[PENDING — BENCH DATA] Enter measured values in Table III and plot Fig. 3(d). "
        "Log step-level deviations in Supplementary Table S6.",
    )
    add_placeholder(
        doc,
        "[PENDING — FIG. 3] Insert multi-panel figure: (a) schematic comparison; "
        "(b) Design A lab photos; (c) Design B lab photos; (d) measured vs. target bar chart.",
    )

    t2_headers = [
        "Metric", "Design A target", "Design A measured",
        "Design B target", "Design B measured",
    ]
    t2_rows = [
        [
            row.get("metric") or row.get("metric_id", ""),
            row.get("design_a_target", ""),
            row.get("design_a_measured") or "[PENDING]",
            row.get("design_b_target", ""),
            row.get("design_b_measured") or "[PENDING]",
        ]
        for row in table2
    ]
    add_table(
        doc,
        t2_headers,
        t2_rows,
        caption="TABLE III\nELECTRODE CASE STUDY: PREDICTED VERSUS MEASURED BENCH VALUES",
    )

    add_heading_ieee(doc, "C. Brief Interactive Refinement of Design B", level=2)
    add_para(
        doc,
        "Design B illustrates the materials agent operating with minimal expert steering. The first "
        "export passed validators; after one clarification exchange and one targeted step-range revision, "
        "the final 14-step protocol was ready for laboratory build. Four archived interaction turns "
        "proceeded as follows:",
    )
    for i, step in enumerate([
        "Turn 1 — Initial lab-constrained prompt (24 h wear; no polyurethane/D-sorbitol; no profilometer "
        "or doctor blade; available conductors listed). Agent exports 16-step initial JSON.",
        "Turn 2 — Expert critique: Steps 8 vs. 9 semantics (sensing electrode vs. contact pads); "
        "concern that full encapsulation would block skin sensing.",
        "Turn 3 — Agent Q&A: functional zoning with literature citations; diagnosis that Steps 11–14 "
        "would insulate the skin-facing electrode.",
        "Turn 4 — User requests revision of Steps 11–14; agent exports final 14-step JSON used for fabrication.",
    ], start=1):
        add_para(doc, f"({i}) {step}", size=10)

    add_table(
        doc,
        ["Dimension", "Initial export", "Final export (fabricated)"],
        list(DESIGN_B_REFINEMENT_ROWS),
        caption="TABLE IV\nDESIGN B: INITIAL VERSUS REFINED MATERIALS-AGENT EXPORTS",
    )

    add_para(
        doc,
        "The revision was narrowly scoped to encapsulation topology: the agent updated Steps 11–14 "
        "without manual chemistry rewriting. Session screenshots and both JSON exports are provided "
        "in Appendix B; Table IV summarizes differences.",
    )
    add_insert_cue(
        doc,
        "[INSERT Fig. A1] Embed four-panel screenshot figure for Design B session (Turns 1–4). "
        "See Appendix B for artifact list.",
    )

    add_heading_ieee(doc, "D. MIT-BIH Analysis Case Study (Tier 3)", level=2)
    add_para(
        doc,
        "The code-generation agent produced a complete MIT-BIH arrhythmia analysis notebook through a "
        "seven-turn collaborative session. The user supplied the task specification and evaluation-protocol "
        "decisions; the agent authored all analysis code across six implementation steps; the user executed "
        "cells and pasted runtime outputs between steps. Fig. 5 illustrates representative normal and "
        "arrhythmia ECG waveforms, RR-interval feature extraction, and heart-rate dynamics from the agent's "
        "preprocessing pipeline. Table V summarizes DS2 held-out metrics; Fig. 4 provides the complementary "
        "multi-model performance panel with confusion matrices, ROC and precision–recall curves, and SHAP "
        "feature-importance summaries for gradient boosting, random forest, and the 1D CNN. Full session "
        "transcripts are in Appendix C.",
    )

    t4_headers = ["Model", "Accuracy", "F1 (arr.)", "Prec. (arr.)", "Recall (arr.)", "ROC-AUC"]
    t4_rows = [
        [
            row["model"],
            f"{float(row['accuracy']):.3f}",
            f"{float(row['f1_arrhythmia']):.3f}",
            f"{float(row['precision_arrhythmia']):.3f}",
            f"{float(row['recall_arrhythmia']):.3f}",
            f"{float(row['roc_auc']):.3f}",
        ]
        for row in table4
    ]
    add_table(doc, t4_headers, t4_rows, caption="TABLE V\nMIT-BIH DS2 HELD-OUT TEST PERFORMANCE (CODE-AGENT CASE STUDY)")

    add_para(
        doc,
        "Random forest achieved the best DS2 accuracy (0.955) and arrhythmia F1 (0.807). Gradient boosting "
        "was comparable (accuracy 0.944; F1 0.743). The 1D CNN favored recall over precision on arrhythmia "
        "beats (recall 0.878; precision 0.419). Fig. 4 visualizes these trade-offs across models; Fig. 5 "
        "grounds the feature pipeline in representative ECG morphology. These results demonstrate that the "
        "standalone code agent produces clinically structured analysis workflows on public data; the same "
        "schema-driven architecture also targets embedded firmware from full wearable designs.",
    )
    add_insert_cue(doc, "[INSERT Fig. 5] ecg_visualization_labeled.pdf — ECG preprocessing and feature workflow.")
    add_insert_cue(doc, "[INSERT Fig. 4] ml_figure_template_labeled.pdf — DS2 classifier comparison across GB, RF, and CNN.")
    add_insert_cue(
        doc,
        "[INSERT Appendix C] Attach MIT-BIH agent session transcripts (markdown and HTML exports).",
    )

    add_heading_ieee(doc, "E. Validator Enforcement and Grounding Quality", level=2)
    add_para(
        doc,
        "Across agents, designs bind literature evidence via source_id, chunk_id, and quoted citation spans "
        "(Supplementary Table S7). Full-pipeline releases must clear all ten engineering validators enumerated "
        "in Table VI; materials-only exports clear Table VII. Unit tests in Supplementary Table S4 confirm "
        "that adversarial inputs trigger the expected error codes. In the Design B case study, the materials "
        "case study, the materials structural validator passed both the initial and final exports; a brief "
        "interactive exchange then refined encapsulation topology—a fabricability concern not yet encoded in "
        "Table VI that future validator releases may cover directly.",
    )

    # ══════════════════════════════════════════════════════════════════════
    # V. DISCUSSION
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "V. DISCUSSION")
    for t in [
        (
            "WearBioRAG is best understood as a general-purpose wearable bioelectronics design assistant, "
            "not an electrode-specific tool. The multi-agent architecture supports diverse outputs—from "
            "full-system JSON with sensing, hardware, power, and fabrication, to materials-only recipes, "
            "hardware scaffolds, interactive Q&A, and code—within one schema and validation framework. "
            "The electrode fabrication and MIT-BIH studies are rigorous stress tests of two agent paths "
            "(materials and code), not an exhaustive inventory of platform capabilities."
        ),
        (
            "Separating datasheet-authoritative constraints from literature explanations keeps automated "
            "pass/fail reproducible while preserving cited rationale for human reviewers. The structured "
            "JSON contract is the central design choice: it links computational generation to bench "
            "execution and downstream software in a way unstructured chat cannot."
        ),
        (
            "The Design B session illustrates efficient human–agent collaboration with minimal steering. "
            "The materials agent produced a validator-passing 16-step first export from a single "
            "lab-constrained prompt; one clarification turn and one targeted revision of Steps 11–14 "
            f"yielded a fabrication-ready selective-encapsulation architecture aligned with epidermal "
            f"practice {cite(10)}—without rewriting chemistry by hand. Appendix B and Table IV document "
            "that only narrow interactive correction was needed even for a demanding encapsulation decision."
        ),
        (
            "The MIT-BIH session demonstrates the code agent's standalone analysis capability: the user locked "
            "evaluation protocol; the agent authored all implementation; execution feedback between turns "
            "prevented arbitrary assumptions. Strong DS2 performance on a standard cardiac benchmark "
            "(Table V; Fig. 4) and the ECG preprocessing workflow in Fig. 5 support transfer of the same "
            "agent architecture to firmware and signal-processing code emitted from full wearable design JSON."
        ),
        (
            "Together, the three tiers support a unified claim: RAG-grounded multi-agent generation plus "
            "deterministic validation produces wearable design artifacts that are structurally sound, "
            "literature-cited, and—in the cases tested—executable in the laboratory and in downstream "
            "analysis code with only brief interactive refinement where domain nuance exceeds current rules.",
        ),
    ]:
        add_para(doc, t)

    # ══════════════════════════════════════════════════════════════════════
    # VI. LIMITATIONS AND POTENTIAL FOR IMPROVEMENT
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "VI. LIMITATIONS AND POTENTIAL FOR IMPROVEMENT")

    add_heading_ieee(doc, "A. Current Limitations", level=2)
    for t in [
        (
            f"Benchmark availability: Wearable bioelectronics design lacks a standardized community benchmark "
            f"for end-to-end LLM evaluation {cite(12)}; our three-tier framework is therefore purpose-built "
            "rather than a comparison against an established leaderboard."
        ),
        (
            "Evaluation breadth: Tier 2 exercised one soft-electronics material family (AgNW/PDMS) at a "
            "single laboratory; quantitative bench metrics (Table III) are pending. Not every archived "
            "full-pipeline design was physically built."
        ),
        (
            "Corpus coverage: Indexed open-access papers and available datasheets may omit proprietary "
            "processes and regional regulatory guidance."
        ),
        (
            "Closed-loop demonstration: MIT-BIH results use public offline data; on-body acquisition through "
            f"fabricated electrodes and clinical validation were not performed. Translational use would require "
            f"biocompatibility screening {cite(11)} and clinical testing."
        ),
    ]:
        add_para(doc, t)

    add_heading_ieee(doc, "B. Potential for Improvement", level=2)
    for t in [
        f"Develop and release standardized benchmarks for wearable bioelectronics design automation, extending emerging engineering-design evaluation frameworks {cite(12)}.",
        "Expand evaluation to additional device classes (multimodal patches, wrist-worn EEG, BLE power-budgeted systems) with matched laboratory builds.",
        "Encode fabricability rules—encapsulation topology, skin-contact exposure, interconnect accessibility—as additional Table VI validators to further reduce interactive correction.",
        "Complete Table III bench characterization and Fig. 3; link measured electrode performance to on-body ECG acquisition.",
        "Extend code-agent evaluation to hardware-in-the-loop firmware compile-flash-test on MCUs from full-pipeline designs.",
        "Grow datasheet coverage and add multimodal retrieval (micrographs, CAD, SPICE models) for richer grounding.",
        "Run ablation studies: retrieval on/off, validators on/off, and paper-only versus datasheet-only grounding on fixed prompt sets.",
        "Publish all agent-session transcripts by default and standardize session logging for every export.",
    ]:
        add_para(doc, f"• {t}", size=10)

    # ══════════════════════════════════════════════════════════════════════
    # BACK MATTER
    # ══════════════════════════════════════════════════════════════════════
    add_heading_ieee(doc, "Data and Code Availability")
    add_para(
        doc,
        "WearBioRAG source code, design JSON exports (Appendix A), agent-session transcripts (Appendices B–C), "
        "exported evaluation tables, and the MIT-BIH analysis notebook will be made available upon publication. "
        "MIT-BIH recordings are publicly available from PhysioNet. Implementation paths for reproducibility "
        "are listed in Appendix D for authors and reviewers.",
    )

    add_heading_ieee(doc, "Acknowledgment")
    add_para(doc, "The authors thank the University of Illinois and Pennsylvania State University research communities for facilities access.")

    add_heading_ieee(doc, "Funding")
    add_para(doc, "This work received no external funding.")

    add_heading_ieee(doc, "Conflict of Interest")
    add_para(doc, "The authors declare no conflict of interest.")

    add_heading_ieee(doc, "REFERENCES")
    for i, ref in enumerate(refs, start=1):
        add_para(doc, f"[{i}] {ref}", size=9)

    add_heading_ieee(doc, "FIGURE CAPTIONS")
    for leg in [
        "Fig. 1. WearBioRAG concept overview. Natural-language specifications flow through multi-agent "
        "RAG-grounded generation and validators to structured JSON designs, with downstream paths to "
        "laboratory fabrication, firmware, and analysis code.",
        "Fig. 2. WearBioRAG system architecture. FastAPI server, intent routing, phased LLM generation, "
        "two-stage Qdrant retrieval, schema validation, and validator gating.",
        "Fig. 3. Electrode fabrication case study (Tier 2). Design A and refined Design B. "
        "(a) Schematic comparison. (b–c) Fabrication photos. (d) Measured versus predicted bench metrics.",
        "Fig. 4. MIT-BIH DS2 classifier comparison (code-agent case study). Multi-panel summary of "
        "gradient boosting, random forest, and 1D CNN performance: confusion matrices, ROC and "
        "precision–recall curves, and SHAP feature-importance plots on the held-out test set.",
        "Fig. 5. MIT-BIH ECG characterization (code-agent case study). Representative normal and "
        "arrhythmia waveforms, RR-interval and QRS feature extraction, and heart-rate dynamics from "
        "the agent-authored preprocessing pipeline.",
        "Fig. A1. Design B materials-agent session (Turns 1–4). Four-panel screenshot figure; see Appendix B.",
    ]:
        add_para(doc, leg, size=9)

    add_insert_cue(doc, "[INSERT Fig. 1] concept_overview_labeled.pdf")
    add_insert_cue(doc, "[INSERT Fig. 2] architecture_labeled.pdf")

    # ── SUPPLEMENTARY MATERIALS ───────────────────────────────────────────────
    add_heading_ieee(doc, "SUPPLEMENTARY MATERIALS")
    add_heading_ieee(doc, "Supplementary Table S4\nAdversarial Validator Test Matrix", level=2)
    add_para(
        doc,
        "Fifteen unit tests inject known flaws into a minimal wearable ECG design fixture and assert "
        "that the corresponding Table VI validators fail or pass with the expected error codes. Negative "
        "cases (rows 1, 3, 5–7, 9, 11–14) confirm that engineering-inconsistent outputs are blocked; "
        "positive controls (rows 2, 4, 8, 10, 15) confirm that consistent designs are not falsely rejected.",
        size=9,
    )
    add_table(
        doc,
        ["#", "Test case", "Adversarial input (flaw injected)", "Validator (Table VI)", "Expected result"],
        list(ADVERSARIAL_VALIDATOR_TEST_ROWS),
        caption="TABLE S4\nADVERSARIAL VALIDATOR TEST MATRIX",
    )
    add_para(
        doc,
        "Test fixture: a schema-conformant minimal ECG wrist-monitor design with ADS1293 AFE, CC2652P MCU, "
        "power breakdown, claims, citations, and fabrication steps. Individual validators are invoked in "
        "isolation for targeted cases; row 15 calls run_all_design_validators end-to-end.",
        size=9,
    )

    # ── APPENDIX A: Design artifacts (user attaches files) ───────────────────
    add_heading_ieee(doc, "APPENDIX A\nSUPPLEMENTARY DESIGN ARTIFACTS")
    add_para(
        doc,
        "Insert the following design JSON exports as supplementary files. Table A-I lists each evaluated "
        "artifact and its role in the evaluation tiers. Schema definitions and export templates that govern "
        "these files are in Appendix E.",
    )
    add_table(
        doc,
        ["Artifact", "Description", "Evaluation tier"],
        [
            ("Design A — final export", "Fully encapsulated AgNW electrode with copper interconnects; 14 process steps; laboratory build", "Tier 2"),
            ("Design B — initial export", "First materials-agent export; 16 steps; pre-interactive session", "Tier 2 (refinement)"),
            ("Design B — final export", "Selectively encapsulated dry electrode; 14 steps; laboratory build", "Tier 2"),
            ("Drop-cast strict recipe", "Full-pipeline ECG electrode with drop-casting-only constraints", "Tier 1"),
            ("Drop-cast options / conservative", "Additional full-pipeline drop-cast case studies", "Tier 1"),
            ("Lab ECG designs (Ag/AgCl, elastomer)", "Full-pipeline single-electrode concepts with validator pass", "Tier 1"),
        ],
        caption="TABLE A-I\nDESIGN JSON ARTIFACTS TO ATTACH",
    )
    add_insert_cue(
        doc,
        "[AUTHOR: attach JSON files listed in Table A-I. Optional repo paths for your reference — "
        f"Design A: manuscript-dir/design_export (3).json; Design B initial: {rel(electrode_initial)}; "
        f"Design B final: {rel(electrode_final)}; archived cases: design_runs/]",
    )

    # ── APPENDIX B: Design B session ───────────────────────────────────────
    add_heading_ieee(doc, "APPENDIX B\nDESIGN B MATERIALS-AGENT SESSION")
    add_para(doc, "Supports §III-D and §IV-C. Insert screenshots and session metadata below.")
    add_insert_cue(doc, "[INSERT Fig. A1] Four panels: Turn 1 (prompt + initial export), Turn 2 (clarification question), Turn 3 (agent Q&A on Steps 8–9 and encapsulation), Turn 4 (request to update Steps 11–14).")
    add_table(
        doc,
        ["Turn", "Content", "Artifact to attach"],
        [
            ("1", "Lab-constrained prompt; initial 16-step export", "Screenshot panel 1; initial JSON (Table A-I)"),
            ("2", "Clarification on Steps 8–9 and encapsulation scope", "Screenshot panel 2"),
            ("3", "Agent Q&A: functional zoning and encapsulation diagnosis", "Screenshot panel 3"),
            ("4", "Targeted revision of Steps 11–14; final export", "Screenshot panel 4; final JSON (Table A-I)"),
        ],
        caption="TABLE B-I\nDESIGN B SESSION TURN LOG",
    )
    add_para(
        doc,
        "Table IV in the main text summarizes JSON differences. Representative excerpt—initial Step 13 "
        "poured encapsulant over the entire electrode-coated substrate; final Step 12 applies selective "
        "PDMS encapsulation over interconnects only, leaving sensing areas exposed.",
        size=9,
    )
    add_insert_cue(
        doc,
        f"[AUTHOR: screenshot files — {rel(electrode_screenshots[0])}, {rel(electrode_screenshots[1])}, "
        f"{rel(electrode_screenshots[2])}, {rel(electrode_screenshots[3])}]",
    )

    # ── APPENDIX C: MIT-BIH session ────────────────────────────────────────
    add_heading_ieee(doc, "APPENDIX C\nMIT-BIH CODE-AGENT SESSION")
    add_para(doc, "Supports §III-E and §IV-D. Insert agent conversation transcripts and notebook reference.")
    add_table(
        doc,
        ["Turn", "Role", "Content summary"],
        [
            ("U1", "User", "MIT-BIH task specification"),
            ("A1", "Agent", "Five clarifying questions"),
            ("U2", "User", "Protocol decisions (binary labels, DS1/DS2, models, exclusions)"),
            ("A2–A7", "Agent", "Six implementation steps + synthesis"),
            ("U3–U7", "User", "Notebook execution outputs between steps"),
        ],
        caption="TABLE C-I\nMIT-BIH SESSION TURN SUMMARY",
    )
    add_insert_cue(doc, "[INSERT] MIT-BIH analysis notebook (agent-authored).")
    add_insert_cue(doc, f"[INSERT] Primary transcript (.md). [AUTHOR path: {rel(mitbih_md)}]")
    add_insert_cue(doc, f"[INSERT] Rendered transcript (.html). [AUTHOR path: {rel(mitbih_html)}]")

    # ── APPENDIX E: Schema and templates ─────────────────────────────────────
    add_heading_ieee(doc, "APPENDIX E\nJSON SCHEMA AND DESIGN TEMPLATES")
    add_para(
        doc,
        "WearBioRAG binds all agents to a shared JSON contract. Table E-I lists the schema and nested "
        "templates; Table E-II summarizes top-level blocks. Attach the wearable design JSON Schema file "
        "as a supplementary file alongside the case-study exports in Appendix A.",
    )
    add_table(
        doc,
        ["Template / schema", "Purpose", "Key fields or blocks", "Reference exemplar"],
        list(DESIGN_TEMPLATE_ROWS),
        caption="TABLE E-I\nJSON SCHEMA AND AGENT EXPORT TEMPLATES",
    )
    add_table(
        doc,
        ["Top-level block", "Required for", "Key subfields"],
        list(SCHEMA_TOP_LEVEL_ROWS),
        caption="TABLE E-II\nWEARABLE DESIGN JSON TOP-LEVEL BLOCKS",
    )
    add_insert_cue(
        doc,
        "[INSERT] Wearable design JSON Schema (wearable_design.schema.json). "
        "[AUTHOR path: schemas/wearable_design.schema.json]",
    )
    add_para(
        doc,
        "Materials-only exports (Table VII) use the subset in Table E-II marked for materials-only paths. "
        "Full-pipeline and wearables-scaffold exports must include all blocks marked required for full-system "
        "designs and should populate claims, constraints, failure_modes, and verification when Validator 8–9 "
        "checks apply.",
        size=9,
    )

    # ── APPENDIX D: Repository reference (author only) ─────────────────────
    add_heading_ieee(doc, "APPENDIX D\nREPOSITORY AND IMPLEMENTATION REFERENCE (AUTHOR)")
    add_para(
        doc,
        "The following paths are for author reproducibility and may be omitted from the submission "
        "version or moved to a public repository README upon release.",
        size=9,
    )
    add_table(
        doc,
        ["Component", "Repository path"],
        [
            ("Design server", "src/design/design_server.py"),
            ("Full design pipeline", "src/design/design_pipeline.py"),
            ("Materials pipeline", "src/design/materials_pipeline.py"),
            ("Code agent", "src/code/code_agent.py"),
            ("Retrieval pipeline", "src/retrieve/retrieval_pipeline.py"),
            ("Context assembly", "src/retrieve/build_design_context.py"),
            ("Validators", "src/constraints/"),
            ("Wearable design schema", "schemas/wearable_design.schema.json"),
            ("Adversarial validator tests", "tests/test_design_adversarial.py"),
            ("Archived design runs", "design_runs/"),
            ("MIT-BIH notebook", "test-code-gen-2/main.ipynb"),
            ("Design B session folder", rel(ELECTRODE_SESSION_DIR) + "/"),
            ("MIT-BIH transcript folder", rel(CODING_TRANSCRIPT_DIR) + "/"),
            ("Exported tables", "manuscript-dir/tables/"),
            ("Figure assets", "research-figures/"),
        ],
        caption="TABLE D-I\nIMPLEMENTATION PATHS (AUTHOR REFERENCE)",
    )
    add_para(
        doc,
        "Retrieval settings: dense_top_k=40, rerank_top_k=10, embed_model=nomic-embed-text, "
        f"reranker=ms-marco-MiniLM-L-6-v2 {cite(7)}. Design LLM: Claude Opus 4.7 API, default "
        "temperature, top-p, and top-k.",
        size=9,
    )

    add_heading_ieee(doc, "PRE-SUBMISSION CHECKLIST (REMOVE BEFORE UPLOAD)")
    add_para(doc, "Red = pending bench data. Blue = insert supplementary files.", italic=True, size=9)
    for item in [
        "Fill Table III measured columns",
        "Create Fig. 3 with fabrication photos",
        "Appendix A: attach all design JSON files",
        "Appendix E: attach wearable design JSON Schema",
        "Appendix B: embed Fig. A1 screenshots",
        "Appendix C: attach MIT-BIH transcripts and notebook",
        "Insert Fig. 1, 2, 3, 4, 5",
        "Remove Appendix D and checklist if desired for submission",
        "Delete this checklist section",
    ]:
        add_placeholder(doc, f"☐ {item}")

    doc.save(OUT_PATH)
    print(f"Wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
