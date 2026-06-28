"""
Interactive design chat loop.

Entry point for the conversational design agent. Generates an initial design
(or loads one from disk), then enters a chat loop where the user can ask
questions or request new designs.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.design.design_pipeline import call_llm, run_design_pipeline, run_phase_3b
from src.design.intent_classifier import classify_intent, summarize_design, CHAT_LLM_PROVIDER
from src.design.design_qa import answer_question


# ── Design display ──────────────────────────────────────────────────────────

def print_design_summary(design: Dict[str, Any]) -> None:
    """Pretty-print a concise design summary to stdout."""
    print("\n" + "=" * 60)
    print("  DESIGN SUMMARY")
    print("=" * 60)

    app = design.get("application", {})
    print(f"\n  Use case:     {app.get('use_case', 'N/A')}")
    print(f"  Wear location: {app.get('wear_location', 'N/A')}")
    print(f"  Target wear:   {app.get('target_wear_time_hours', '?')}h")

    sensing = design.get("sensing", {})
    for sig in sensing.get("signals", []):
        print(f"  Signal:        {sig.get('signal_type', '?')} via {sig.get('sensor_part', sig.get('sensor_type', '?'))}")
    print(f"  Sampling rate: {sensing.get('sampling_rate_hz', '?')} Hz")

    hw = design.get("hardware", {})
    print(f"  MCU:           {hw.get('mcu', '?')}")
    print(f"  Wireless:      {hw.get('wireless', '?')}")

    power = design.get("power", {})
    print(f"  Battery:       {power.get('battery_capacity_mAh', '?')} mAh")
    print(f"  Avg current:   {power.get('estimated_average_current_mA', '?')} mA")
    print(f"  Runtime:       {power.get('estimated_runtime_hours', '?')}h")

    materials = design.get("materials", {})
    print(f"  Substrate:     {materials.get('substrate', '?')}")
    print(f"  Electrode:     {materials.get('electrode_material', '?')}")
    print(f"  Encapsulation: {materials.get('encapsulation', '?')}")

    fab = design.get("fabrication", {})
    steps = fab.get("process_steps", [])
    print(f"  Fab steps:     {len(steps)}")

    citations = design.get("citations", [])
    print(f"  Citations:     {len(citations)}")

    valid, errors = run_phase_3b(design)
    status = "✓ Valid" if valid else f"✗ {len(errors)} error(s)"
    print(f"  Validation:    {status}")
    print("=" * 60 + "\n")


# ── Chat loop ───────────────────────────────────────────────────────────────

def run_chat(
    initial_prompt: Optional[str] = None,
    load_path: Optional[str] = None,
    two_pass: bool = False,
    verbose: bool = True,
    chat_provider: Optional[str] = None,
) -> None:
    """
    Run the interactive design chat loop.

    Args:
        initial_prompt: Design prompt to generate initial design.
        load_path: Path to an existing design JSON to load instead of generating.
        two_pass: Use two-pass pipeline for design generation.
        verbose: Print pipeline progress.
        chat_provider: LLM provider for chat operations (intent classification,
                       Q&A, conversational). Defaults to CHAT_LLM_PROVIDER ('claude').
                       Design generation always uses DESIGN_LLM_PROVIDER env var.
    """
    design: Optional[Dict[str, Any]] = None
    chat_history: List[Dict[str, str]] = []
    provider = chat_provider or CHAT_LLM_PROVIDER

    # ── Load or generate initial design ─────────────────────────────────
    if load_path:
        path = Path(load_path)
        if not path.exists():
            print(f"Error: File not found: {load_path}")
            return
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Support both raw design and wrapper format (with "design" key)
        if "design" in data:
            design = data["design"]
            print(f"Loaded design from: {load_path}")
            if data.get("input", {}).get("task_spec"):
                print(f"Original prompt: {data['input']['task_spec'][:100]}...")
        else:
            design = data
            print(f"Loaded design from: {load_path}")
        print_design_summary(design)

    elif initial_prompt:
        print(f"\nGenerating design for: {initial_prompt[:100]}...")
        print("This may take a few minutes.\n")
        try:
            design = run_design_pipeline(
                initial_prompt, verbose=verbose, two_pass=two_pass
            )
            print_design_summary(design)
        except Exception as e:
            print(f"\nError generating design: {e}")
            print("You can still chat or try a different prompt.\n")

    else:
        print("\nNo design loaded. You can start by describing what you want to design.")
        print("Example: 'Design a drop-cast ECG electrode with PEDOT:PSS and AgNW'\n")

    # ── Chat loop ───────────────────────────────────────────────────────
    print("─" * 60)
    print("  DESIGN CHAT")
    print("  Commands: /quit  /show  /export <path>  /help")
    print("─" * 60)
    print()

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not user_input:
            continue

        # ── Special commands ────────────────────────────────────────────
        if user_input.lower() in ("/quit", "/exit", "/q"):
            print("Goodbye!")
            break

        if user_input.lower() == "/help":
            print("\nCommands:")
            print("  /show          — Re-display the current design summary")
            print("  /export <path> — Save design JSON to file")
            print("  /quit          — Exit the chat")
            print("  /help          — Show this help")
            print("\nOr just type a question or request!\n")
            continue

        if user_input.lower() == "/show":
            if design:
                print_design_summary(design)
            else:
                print("No design loaded.\n")
            continue

        if user_input.lower().startswith("/export"):
            if not design:
                print("No design to export.\n")
                continue
            parts = user_input.split(maxsplit=1)
            export_path = parts[1] if len(parts) > 1 else "design_export.json"
            try:
                Path(export_path).parent.mkdir(parents=True, exist_ok=True)
                with open(export_path, "w", encoding="utf-8") as f:
                    json.dump(design, f, indent=2, ensure_ascii=False)
                print(f"Design exported to: {export_path}\n")
            except Exception as e:
                print(f"Export failed: {e}\n")
            continue

        # ── Intent classification ───────────────────────────────────────
        design_summary = summarize_design(design) if design else None

        print("  [classifying intent...]")
        intent_result = classify_intent(user_input, design_summary, chat_history, chat_provider=provider)
        intent = intent_result["intent"]

        if intent == "new_design":
            _handle_new_design(
                intent_result, user_input, chat_history, design, two_pass, verbose, chat_provider=provider
            )
            # Update design reference if a new design was generated
            if intent_result.get("_new_design"):
                design = intent_result["_new_design"]

        elif intent == "question":
            _handle_question(user_input, design, chat_history, chat_provider=provider)

        else:  # "other"
            _handle_other(user_input, chat_history, chat_provider=provider)


def _handle_new_design(
    intent_result: Dict[str, Any],
    user_input: str,
    chat_history: List[Dict[str, str]],
    current_design: Optional[Dict[str, Any]],
    two_pass: bool,
    verbose: bool,
    chat_provider: Optional[str] = None,
) -> None:
    """Handle a new_design intent: confirm, then generate."""
    design_prompt = intent_result.get("design_prompt") or user_input
    reasoning = intent_result.get("reasoning", "")

    print(f"\n  Intent: NEW DESIGN (confidence: {intent_result.get('confidence', '?'):.0%})")
    if reasoning:
        print(f"  Reasoning: {reasoning}")
    print(f"\n  Proposed design prompt:")
    print(f"  ┌{'─' * 56}┐")
    # Word-wrap the prompt for display
    words = design_prompt.split()
    line = "  │ "
    for word in words:
        if len(line) + len(word) + 1 > 57:
            print(f"{line:<58}│")
            line = "  │ " + word
        else:
            line = line + " " + word if line != "  │ " else line + word
    if line.strip("│ "):
        print(f"{line:<58}│")
    print(f"  └{'─' * 56}┘")

    try:
        confirm = input("\n  Generate this design? [y/n]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\n  Cancelled. Responding as a question instead...\n")
        _handle_question(user_input, current_design, chat_history, chat_provider=chat_provider)
        return

    if confirm not in ("y", "yes"):
        print("  Cancelled. Responding as a question instead...\n")
        _handle_question(user_input, current_design, chat_history, chat_provider=chat_provider)
        return

    print("\n  Generating new design... (this may take a few minutes)\n")
    try:
        new_design = run_design_pipeline(design_prompt, verbose=verbose, two_pass=two_pass)
        intent_result["_new_design"] = new_design
        print_design_summary(new_design)
        chat_history.append({"role": "user", "content": user_input})
        chat_history.append({
            "role": "assistant",
            "content": f"Generated a new design. {summarize_design(new_design)}",
        })
    except Exception as e:
        print(f"\n  Error generating design: {e}\n")
        chat_history.append({"role": "user", "content": user_input})
        chat_history.append({"role": "assistant", "content": f"Design generation failed: {e}"})


def _handle_question(
    question: str,
    design: Optional[Dict[str, Any]],
    chat_history: List[Dict[str, str]],
    chat_provider: Optional[str] = None,
) -> None:
    """Handle a question intent: RAG answer with citations."""
    print("  [retrieving context and generating answer...]\n")
    result = answer_question(question, design, chat_history, chat_provider=chat_provider)

    answer = result["answer"]
    citations = result["citations"]

    print(f"Assistant: {answer}\n")

    if citations:
        print("  Sources:")
        for c in citations[:5]:
            source = c.get("source_id", "?")
            title = c.get("title", "")
            label = f"{source}" + (f" — {title}" if title else "")
            print(f"    • {label}")
        if len(citations) > 5:
            print(f"    ... and {len(citations) - 5} more")
        print()

    chat_history.append({"role": "user", "content": question})
    chat_history.append({"role": "assistant", "content": answer})


def _handle_other(
    message: str,
    chat_history: List[Dict[str, str]],
    chat_provider: Optional[str] = None,
) -> None:
    """Handle an 'other' intent: simple conversational response."""
    provider = chat_provider or CHAT_LLM_PROVIDER
    try:
        response = call_llm([
            {"role": "system", "content": "You are a friendly wearable-device design assistant. Respond briefly and helpfully."},
            {"role": "user", "content": message},
        ], provider=provider)
    except Exception:
        response = "I'm here to help with wearable device designs! You can ask me questions about a design or request a new one."

    print(f"Assistant: {response}\n")
    chat_history.append({"role": "user", "content": message})
    chat_history.append({"role": "assistant", "content": response})
