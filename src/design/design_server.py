"""
FastAPI backend for the design chat web UI.

Serves the chat API and static frontend files.
Endpoints:
  POST /api/chat        — Send a message to the agent
  POST /api/design/load — Load design from file path
  POST /api/design/new  — Generate new design from prompt (long-running)
  GET  /api/design      — Get current design JSON
  GET  /api/status      — Server health + provider info
"""

import json
import os
import sys
import asyncio
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

# Repo root
_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT))

from dotenv import load_dotenv
load_dotenv(_REPO_ROOT / ".env")

from src.design.design_pipeline import run_design_pipeline, run_phase_3b
from src.design.intent_classifier import (
    classify_intent, summarize_design,
    CLASSIFIER_LLM_PROVIDER, CHAT_LLM_PROVIDER,
)
from src.design.design_qa import answer_question

# Materials agent imports
from src.design.materials_pipeline import (
    run_materials_pipeline,
    modify_materials_in_design,
    validate_materials_design,
)
from src.design.materials_intent_classifier import (
    classify_materials_intent,
    summarize_materials,
)
from src.design.materials_qa import answer_materials_question

# Wearables scaffold agent imports
from src.design.wearables_pipeline import (
    scaffold_from_materials,
    validate_wearables_design,
)
from src.design.wearables_intent_classifier import (
    classify_wearables_intent,
    summarize_wearables,
)
from src.design.wearables_qa import answer_wearables_question

# Code agent imports
from src.code.code_intent_classifier import (
    classify_code_intent,
    summarize_code_context,
)

# ── App state ───────────────────────────────────────────────────────────────

def get_smart_history(chat_history: list, keep_recent: int = 15) -> list:
    """Retains the first 2 messages for initial context + the trailing 'keep_recent' messages."""
    if len(chat_history) <= keep_recent + 2:
        return chat_history
    out = chat_history[:2]
    out.append({"role": "system", "content": f"[{len(chat_history) - keep_recent - 2} turns of conversation omitted for brevity]"})
    out.extend(chat_history[-keep_recent:])
    return out


app = FastAPI(title="Design Chat Agent", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory state (single-user localhost)
_state: Dict[str, Any] = {
    "design": None,
    "chat_history": [],
    "generating": False,
    "uploaded_files": [], # List of dicts: {"filename": str, "content": str}
}


# ── Models ──────────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str
    force_intent: Optional[str] = None  # Skip classification, force this intent

class LoadDesignRequest(BaseModel):
    path: str

class NewDesignRequest(BaseModel):
    prompt: str
    two_pass: bool = True

class ConfirmDesignRequest(BaseModel):
    prompt: str
    two_pass: bool = True

class CodeGenerateRequest(BaseModel):
    prompt: Optional[str] = None
    force: bool = False

class MaterialsDesignRequest(BaseModel):
    prompt: str

class WearablesScaffoldRequest(BaseModel):
    prompt: Optional[str] = None


# ── API endpoints ───────────────────────────────────────────────────────────

@app.get("/api/status")
async def status():
    return {
        "ok": True,
        "classifier_provider": CLASSIFIER_LLM_PROVIDER,
        "chat_provider": CHAT_LLM_PROVIDER,
        "design_provider": os.environ.get("DESIGN_LLM_PROVIDER", "ollama"),
        "has_design": _state["design"] is not None,
        "generating": _state["generating"],
    }


@app.get("/api/chat/export")
async def export_chat():
    return {"chat_history": _state["chat_history"]}


@app.get("/api/design")
async def get_design():
    if _state["design"] is None:
        return {"design": None, "summary": None, "valid": None}
    design = _state["design"]
    valid, errors = run_phase_3b(design)
    return {
        "design": design,
        "summary": summarize_design(design),
        "valid": valid,
        "errors": errors if not valid else [],
    }


@app.post("/api/design/load")
async def load_design(req: LoadDesignRequest):
    path = Path(req.path)
    if not path.is_absolute():
        path = _REPO_ROOT / path
    if not path.exists():
        raise HTTPException(404, f"File not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if "design" in data:
            _state["design"] = data["design"]
        else:
            _state["design"] = data
        _state["chat_history"] = []
        design = _state["design"]
        valid, errors = run_phase_3b(design)
        return {
            "design": design,
            "summary": summarize_design(design),
            "valid": valid,
        }
    except Exception as e:
        raise HTTPException(400, f"Failed to load: {e}")


@app.post("/api/chat")
async def chat(req: ChatRequest):
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "Empty message")

    design = _state["design"]
    chat_history = _state["chat_history"]
    design_summary = summarize_design(design) if design else None

    # 1. Classify intent (or use forced intent)
    if req.force_intent and req.force_intent in ("question", "other"):
        intent = req.force_intent
        intent_result = {"intent": intent, "confidence": 1.0, "reasoning": "Forced intent"}
    else:
        intent_result = await asyncio.to_thread(
            classify_intent, message, design_summary, chat_history
        )
        intent = intent_result["intent"]

    # 2. Route
    if intent == "new_design":
        # Don't generate yet — ask user to confirm
        design_prompt = intent_result.get("design_prompt") or message
        _state["chat_history"].append({"role": "user", "content": message})
        response_text = (
            f"I'd like to generate a new design with this prompt:\n\n"
            f"**\"{design_prompt}\"**\n\n"
            f"Would you like me to proceed?"
        )
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "new_design_confirm",
            "intent": intent,
            "confidence": intent_result.get("confidence", 0),
            "reasoning": intent_result.get("reasoning", ""),
            "design_prompt": design_prompt,
            "response": response_text,
        }

    elif intent == "question":
        # Answer via RAG (Claude — quality)
        result = await asyncio.to_thread(
            answer_question, message, design, chat_history
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": result["answer"]})
        return {
            "type": "answer",
            "intent": intent,
            "response": result["answer"],
            "citations": result["citations"],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    else:  # "other"
        from src.design.design_pipeline import call_llm
        llm_messages = [{"role": "system", "content": "You are a friendly wearable-device design assistant. Respond briefly and helpfully."}]
        recent = get_smart_history(chat_history)
        llm_messages.extend(recent)
        llm_messages.append({"role": "user", "content": message})

        response = await asyncio.to_thread(
            call_llm,
            llm_messages,
            None,  # model
            CHAT_LLM_PROVIDER,  # provider
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": response})
        return {
            "type": "answer",
            "intent": intent,
            "response": response,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }


@app.post("/api/design/generate")
async def generate_design(req: ConfirmDesignRequest):
    if _state["generating"]:
        raise HTTPException(409, "A design is already being generated")

    _state["generating"] = True
    try:
        chat_history = _state["chat_history"]
        design = await asyncio.to_thread(
            run_design_pipeline, req.prompt, 3, True, req.two_pass, chat_history
        )
        _state["design"] = design
        valid, errors = run_phase_3b(design)

        summary = summarize_design(design)
        _state["chat_history"].append({
            "role": "assistant",
            "content": f"New design generated. {summary}",
        })
        return {
            "design": design,
            "summary": summary,
            "valid": valid,
            "errors": errors if not valid else [],
        }
    except Exception as e:
        raise HTTPException(500, f"Design generation failed: {e}\n{traceback.format_exc()}")
    finally:
        _state["generating"] = False


@app.post("/api/chat/clear")
async def clear_chat():
    _state["chat_history"] = []
    return {"ok": True}


@app.post("/api/upload")
async def upload_files(files: List[UploadFile] = File(...)):
    uploaded = []
    design_loaded = False
    for file in files:
        content = await file.read()
        text_content = content.decode("utf-8", errors="replace")
        
        # Check if it's a JSON design file
        if file.filename.endswith(".json"):
            try:
                data = json.loads(text_content)
                if "application" in data and "sensing" in data:
                    _state["design"] = data.get("design", data)
                    _state["chat_history"] = []
                    design_loaded = True
                    continue # Don't add to general uploads if it's the main design
            except json.JSONDecodeError:
                pass
                
        # Otherwise store as auxiliary context
        uploaded.append({
            "filename": file.filename,
            "content": text_content
        })
    
    _state["uploaded_files"] = uploaded
    
    response = {"message": f"Successfully uploaded {len(files)} files", "files": [f["filename"] for f in uploaded]}
    if design_loaded:
        design = _state["design"]
        valid, errors = run_phase_3b(design)
        response["design_loaded"] = True
        response["design"] = design
        response["summary"] = summarize_design(design)
        response["valid"] = valid
        
    return response


@app.post("/api/code/generate")
async def generate_code(req: CodeGenerateRequest):
    from src.code.code_agent import generate_code_for_design
    
    design = _state["design"] or {}
    uploaded = _state.get("uploaded_files", [])
    
    if not req.force and not design and not uploaded:
        raise HTTPException(400, "No design or uploaded files available for code generation")
        
    try:
        files = await asyncio.to_thread(
            generate_code_for_design,
            design=design,
            force=req.force,
            provider=os.environ.get("CODE_LLM_PROVIDER", "claude"),
            user_prompt_override=req.prompt,
            uploaded_files=uploaded
        )
        return {"files": files}
    except Exception as e:
        raise HTTPException(500, f"Code generation failed: {e}\n{traceback.format_exc()}")


@app.post("/api/code/chat")
async def code_chat(req: ChatRequest):
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "Empty message")

    chat_history = _state["chat_history"]
    uploaded = _state.get("uploaded_files", [])
    file_context = summarize_code_context(uploaded) if uploaded else None

    # 1. Classify intent (code-scoped)
    if req.force_intent and req.force_intent in ("question", "other"):
        intent = req.force_intent
        intent_result = {"intent": intent, "confidence": 1.0, "reasoning": "Forced intent"}
    else:
        intent_result = await asyncio.to_thread(
            classify_code_intent, message, file_context, chat_history
        )
        intent = intent_result["intent"]

    # 2. Route
    if intent == "out_of_scope":
        _state["chat_history"].append({"role": "user", "content": message})
        response_text = (
            "This question appears to be about wearable design, materials, or hardware, "
            "which is outside my coding scope.\n\n"
            "Would you like to switch to the **Full Wearables Agent** or the "
            "**Materials Agent** to handle this?"
        )
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "mode_switch_confirm",
            "intent": "out_of_scope",
            "response": response_text,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    elif intent == "code_generate":
        code_prompt = intent_result.get("code_prompt") or message
        _state["chat_history"].append({"role": "user", "content": message})
        response_text = (
            f"I'd like to generate code for this task:\n\n"
            f"**\"{code_prompt}\"**\n\n"
        )
        if uploaded:
            response_text += f"Using {len(uploaded)} uploaded file(s) as context.\n\n"
        response_text += "Would you like me to proceed?"
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "new_design_confirm",
            "intent": "code_generate",
            "confidence": intent_result.get("confidence", 0),
            "reasoning": intent_result.get("reasoning", ""),
            "design_prompt": code_prompt,
            "response": response_text,
        }

    elif intent == "question":
        # Answer coding questions directly via LLM (no RAG needed)
        from src.design.design_pipeline import call_llm
        system_msg = (
            "You are an expert software engineer and coding assistant. "
            "Answer programming questions clearly and concisely. "
            "Include code examples when helpful. "
            "If the user has uploaded files, reference them in your answer."
        )
        llm_messages = [
            {"role": "system", "content": system_msg},
        ]
        if file_context:
            llm_messages.append({"role": "user", "content": f"Context — uploaded files:\n{file_context}"})
            llm_messages.append({"role": "assistant", "content": "I've reviewed the uploaded files. What would you like to know?"})
        recent = get_smart_history(chat_history)
        llm_messages.extend(recent)
        llm_messages.append({"role": "user", "content": message})

        response = await asyncio.to_thread(
            call_llm, llm_messages, None, CHAT_LLM_PROVIDER
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": response})
        return {
            "type": "answer",
            "intent": intent,
            "response": response,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    else:  # "other"
        from src.design.design_pipeline import call_llm
        llm_messages = [{"role": "system", "content": "You are a friendly coding assistant. Respond briefly and helpfully. You specialize in writing and debugging code."}]
        recent = get_smart_history(chat_history)
        llm_messages.extend(recent)
        llm_messages.append({"role": "user", "content": message})

        response = await asyncio.to_thread(
            call_llm,
            llm_messages,
            None,
            CHAT_LLM_PROVIDER,
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": response})
        return {
            "type": "answer",
            "intent": intent,
            "response": response,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }


# ── Materials Agent endpoints ───────────────────────────────────────────────


@app.post("/api/materials/chat")
async def materials_chat(req: ChatRequest):
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "Empty message")

    design = _state["design"]
    chat_history = _state["chat_history"]
    design_summary = summarize_materials(design) if design else None

    # 1. Classify intent (materials-scoped)
    if req.force_intent and req.force_intent in ("question", "other"):
        intent = req.force_intent
        intent_result = {"intent": intent, "confidence": 1.0, "reasoning": "Forced intent"}
    else:
        intent_result = await asyncio.to_thread(
            classify_materials_intent, message, design_summary, chat_history
        )
        intent = intent_result["intent"]

    # 2. Route
    if intent == "out_of_scope":
        _state["chat_history"].append({"role": "user", "content": message})
        reasoning = intent_result.get("reasoning", "")
        response_text = (
            f"This question appears to be about hardware, circuits, or system-level design, "
            f"which is outside my materials-focused scope.\n\n"
            f"Would you like to switch to the **Full Wearables Agent** to handle this?"
        )
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "mode_switch_confirm",
            "intent": "out_of_scope",
            "response": response_text,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    elif intent == "materials_design":
        design_prompt = intent_result.get("design_prompt") or message
        _state["chat_history"].append({"role": "user", "content": message})
        response_text = (
            f"I'd like to generate a materials design with this prompt:\n\n"
            f"**\"{design_prompt}\"**\n\n"
            f"Would you like me to proceed?"
        )
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "new_design_confirm",
            "intent": "materials_design",
            "confidence": intent_result.get("confidence", 0),
            "reasoning": intent_result.get("reasoning", ""),
            "design_prompt": design_prompt,
            "response": response_text,
        }

    elif intent == "question":
        result = await asyncio.to_thread(
            answer_materials_question, message, design, chat_history
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": result["answer"]})
        return {
            "type": "answer",
            "intent": intent,
            "response": result["answer"],
            "citations": result["citations"],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    else:  # "other"
        from src.design.design_pipeline import call_llm
        llm_messages = [{"role": "system", "content": "You are a friendly materials science assistant for wearable devices. Respond briefly and helpfully. You only assist with materials, electrodes, substrates, and fabrication."}]
        recent = get_smart_history(chat_history)
        llm_messages.extend(recent)
        llm_messages.append({"role": "user", "content": message})

        response = await asyncio.to_thread(
            call_llm,
            llm_messages,
            None,
            CHAT_LLM_PROVIDER,
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": response})
        return {
            "type": "answer",
            "intent": intent,
            "response": response,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }


@app.post("/api/materials/generate")
async def generate_materials_design(req: MaterialsDesignRequest):
    if _state["generating"]:
        raise HTTPException(409, "A design is already being generated")

    _state["generating"] = True
    try:
        chat_history = _state["chat_history"]
        existing = _state["design"]
        if existing:
            # Modify materials in existing design
            design = await asyncio.to_thread(
                modify_materials_in_design, existing, req.prompt, chat_history
            )
        else:
            # Generate fresh materials-only design
            design = await asyncio.to_thread(
                run_materials_pipeline, req.prompt, 3, True, chat_history
            )
        _state["design"] = design
        valid, errors = validate_materials_design(design)

        summary = summarize_materials(design)
        _state["chat_history"].append({
            "role": "assistant",
            "content": f"Materials design generated. {summary}",
        })
        return {
            "design": design,
            "summary": summary,
            "valid": valid,
            "errors": errors if not valid else [],
        }
    except Exception as e:
        raise HTTPException(500, f"Materials design generation failed: {e}\n{traceback.format_exc()}")
    finally:
        _state["generating"] = False


@app.get("/api/materials/design")
async def get_materials_design():
    if _state["design"] is None:
        return {"design": None, "summary": None, "valid": None}
    design = _state["design"]
    valid, errors = validate_materials_design(design)
    return {
        "design": design,
        "summary": summarize_materials(design),
        "valid": valid,
        "errors": errors if not valid else [],
    }


# ── Wearables Scaffold Agent endpoints ───────────────────────────────────


@app.post("/api/wearables/chat")
async def wearables_chat(req: ChatRequest):
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "Empty message")

    design = _state["design"]
    chat_history = _state["chat_history"]
    design_summary = summarize_wearables(design) if design else None

    if req.force_intent and req.force_intent in ("question", "other"):
        intent = req.force_intent
        intent_result = {"intent": intent, "confidence": 1.0, "reasoning": "Forced intent"}
    else:
        intent_result = await asyncio.to_thread(
            classify_wearables_intent, message, design_summary, chat_history
        )
        intent = intent_result["intent"]

    if intent == "out_of_scope":
        _state["chat_history"].append({"role": "user", "content": message})
        response_text = (
            "This question appears to be about materials, electrodes, or fabrication "
            "chemistry, which is handled by the **Materials Agent**.\n\n"
            "Please toggle to the **Materials Agent** for help with this topic."
        )
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "answer",
            "intent": "out_of_scope",
            "response": response_text,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    elif intent == "wearables_scaffold":
        if not design or not design.get("materials"):
            _state["chat_history"].append({"role": "user", "content": message})
            response_text = (
                "I need a materials design to scaffold from. Please generate or load a "
                "materials design first using the **Materials Agent**, then switch back here."
            )
            _state["chat_history"].append({"role": "assistant", "content": response_text})
            return {
                "type": "answer",
                "intent": "wearables_scaffold",
                "response": response_text,
                "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
            }

        design_prompt = intent_result.get("design_prompt") or message
        _state["chat_history"].append({"role": "user", "content": message})
        response_text = (
            f"I'll scaffold a full wearable design from your materials design:\n\n"
            f"**\"{design_prompt}\"**\n\n"
            f"This will add sensing, hardware, power, and signal processing. Proceed?"
        )
        _state["chat_history"].append({"role": "assistant", "content": response_text})
        return {
            "type": "new_design_confirm",
            "intent": "wearables_scaffold",
            "confidence": intent_result.get("confidence", 0),
            "reasoning": intent_result.get("reasoning", ""),
            "design_prompt": design_prompt,
            "response": response_text,
        }

    elif intent == "question":
        result = await asyncio.to_thread(
            answer_wearables_question, message, design, chat_history
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": result["answer"]})
        return {
            "type": "answer",
            "intent": intent,
            "response": result["answer"],
            "citations": result["citations"],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }

    else:  # "other"
        from src.design.design_pipeline import call_llm
        llm_messages = [{"role": "system", "content": "You are a friendly wearable-device hardware design assistant. Respond briefly and helpfully. You specialize in scaffolding full wearable designs from materials-only designs."}]
        recent = get_smart_history(chat_history)
        llm_messages.extend(recent)
        llm_messages.append({"role": "user", "content": message})

        response = await asyncio.to_thread(
            call_llm,
            llm_messages,
            None,
            CHAT_LLM_PROVIDER,
        )
        _state["chat_history"].append({"role": "user", "content": message})
        _state["chat_history"].append({"role": "assistant", "content": response})
        return {
            "type": "answer",
            "intent": intent,
            "response": response,
            "citations": [],
            "classifier_provider": CLASSIFIER_LLM_PROVIDER,
            "response_provider": CHAT_LLM_PROVIDER,
        }


@app.post("/api/wearables/generate")
async def generate_wearables_design(req: WearablesScaffoldRequest):
    if _state["generating"]:
        raise HTTPException(409, "A design is already being generated")

    existing = _state["design"]
    if not existing or not existing.get("materials"):
        raise HTTPException(
            400,
            "No materials design loaded. Generate a materials design first, then scaffold."
        )

    _state["generating"] = True
    try:
        design = await asyncio.to_thread(
            scaffold_from_materials, existing, req.prompt, 3, True
        )
        _state["design"] = design
        valid, errors = validate_wearables_design(design)

        summary = summarize_wearables(design)
        _state["chat_history"].append({
            "role": "assistant",
            "content": f"Wearable design scaffolded. {summary}",
        })
        return {
            "design": design,
            "summary": summary,
            "valid": valid,
            "errors": errors if not valid else [],
        }
    except Exception as e:
        raise HTTPException(500, f"Wearables scaffold failed: {e}\n{traceback.format_exc()}")
    finally:
        _state["generating"] = False


@app.get("/api/wearables/design")
async def get_wearables_design():
    if _state["design"] is None:
        return {"design": None, "summary": None, "valid": None}
    design = _state["design"]
    valid, errors = validate_wearables_design(design)
    return {
        "design": design,
        "summary": summarize_wearables(design),
        "valid": valid,
        "errors": errors if not valid else [],
    }


# ── Serve frontend ──────────────────────────────────────────────────────────

_FRONTEND_DIR = _REPO_ROOT / "frontend"


@app.get("/")
async def index():
    return FileResponse(_FRONTEND_DIR / "index.html")


# Mount static files (CSS, JS) after API routes
app.mount("/static", StaticFiles(directory=str(_FRONTEND_DIR)), name="static")
