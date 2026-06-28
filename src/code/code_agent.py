import json
import re
from typing import Dict, Any, Optional

from src.design.design_pipeline import call_llm

_CODE_AGENT_SYSTEM = """You are an expert embedded software engineer. Your task is to write code for a wearable device based on its hardware and software design specifications.

You will receive the design JSON context containing details about the MCU, sensors, processing pipeline, and software requirements.

Your goals:
1. Write the necessary firmware, scripts, or application code to fulfill the design requirements.
2. Ensure the code aligns with the specified hardware (e.g., if the MCU is an nRF52, write Zephyr or Arduino core C++ code for it).
3. Follow best practices for low-power operation if battery constraints are mentioned.

OUTPUT FORMAT:
You must output each code file wrapped in XML tags specifying the filename. Do not write markdown blocks inside the XML tags unless they are part of the file itself.

Example:
<file name="main.c">
#include <stdio.h>
int main() {
    return 0;
}
</file>

<file name="platformio.ini">
[env:nrf52_dk]
platform = nordicnrf52
</file>

Provide brief explanations OUTSIDE the <file> tags if needed, but the code must be strictly inside the tags."""

def generate_code_for_design(
    design: Dict[str, Any], 
    force: bool = False,
    provider: str = "claude",
    user_prompt_override: Optional[str] = None,
    uploaded_files: Optional[list] = None
) -> Dict[str, str]:
    """
    Generate code files from a design JSON.
    Returns a dictionary mapping filenames to file contents.
    """
    software = design.get("software", {})
    if not force and not software.get("requires_code"):
        return {}

    # Extract relevant context to avoid overloading the context window
    context = {
        "hardware": design.get("hardware", {}),
        "sensing": design.get("sensing", {}),
        "signal_processing": design.get("signal_processing", {}),
        "power_constraints": design.get("constraints", {}).get("max_current_mA"),
        "software_requirements": software.get("description", "Implement standard firmware for the specified hardware and sensors.")
    } if design else {}

    user_prompt = ""
    if design:
        user_prompt += f"Design Context:\n{json.dumps(context, indent=2)}\n\n"
        
    if uploaded_files:
        user_prompt += "Uploaded Files Context:\n"
        for f in uploaded_files:
            user_prompt += f"--- {f.get('filename')} ---\n{f.get('content')}\n\n"

    if user_prompt_override:
        user_prompt += f"\nUser Instruction:\n{user_prompt_override}\n\n"
        
    if not user_prompt.strip():
        user_prompt = "Please generate the required code files."
    else:
        user_prompt += "Please generate the required code files based on the context and instructions above."

    messages = [
        {"role": "system", "content": _CODE_AGENT_SYSTEM},
        {"role": "user", "content": user_prompt}
    ]

    response = call_llm(messages, provider=provider)

    # Extract files
    files = {}
    pattern = re.compile(r'<file\s+name="([^"]+)">\s*(.*?)\s*</file>', re.DOTALL)
    for match in pattern.finditer(response):
        filename = match.group(1).strip()
        content = match.group(2)
        files[filename] = content

    return files
