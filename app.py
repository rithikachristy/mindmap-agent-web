"""
AI Mind-Map Agent -- web app entrypoint (FastAPI, deployed on Vercel).

This is the same 3-agent design documented in the project's architecture
plan (Intake -> Architect -> Research & Critique, with the two
human-in-the-loop decision rules, the depth/redundancy stopping tests, and
the user-initiated edit/delete channel) -- rebuilt as a stateless HTTP API
so it can run as Vercel Functions instead of an interactive CLI script.

Stateless-by-design: nothing is persisted server-side between requests.
The frontend (public/index.html) holds the current outline text and the
Intake conversation, and sends the relevant piece back with each call.
This sidesteps the fact that Vercel's Python functions don't have a
persistent filesystem between invocations -- the original CLI version's
local JSON/JSONL storage (storage/store.py) doesn't carry over here, and
that's a deliberate, documented simplification for this deployment, not an
oversight (see the architecture doc's capability-check notes). Full
versioning/audit-trail storage is still fully working in the CLI path this
was built from; wiring equivalent persistence into this deployment (e.g.
Vercel KV or Postgres) is a natural Week 2-3 upgrade, not Week 1 scope.
"""

import os
import sys

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(__file__))

from lib import llm, patch
from lib.prompts import INTAKE_PROMPT, ARCHITECT_PROMPT, CRITIQUE_PROMPT

app = FastAPI()


# ---------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------

class Turn(BaseModel):
    role: str
    content: str


class IntakeRequest(BaseModel):
    conversation: list[Turn]


class DraftRequest(BaseModel):
    brief: dict


class CritiqueRequest(BaseModel):
    outline: str


class RefineRequest(BaseModel):
    outline: str
    branch: str
    question: str | None = None
    answer: str


class EditRequest(BaseModel):
    outline: str
    branch: str
    action: str = "edit"  # "edit" | "delete"
    requested_change: str | None = None
    override: bool = False  # true when the user is proceeding past a prior "concern"


# ---------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------

@app.post("/api/intake")
def api_intake(req: IntakeRequest):
    """
    One turn of the Intake conversation. Returns either another clarifying
    question or the final structured brief -- the frontend keeps calling
    this, growing `conversation`, until `type == "brief"`.
    """
    messages = [{"role": t.role, "content": t.content} for t in req.conversation]
    text = llm.complete(INTAKE_PROMPT, messages)
    try:
        import json
        brief = json.loads(text)
        return {"type": "brief", "brief": brief}
    except Exception:
        return {"type": "question", "question": text.strip()}


@app.post("/api/draft")
def api_draft(req: DraftRequest):
    """Architect, MODE 1 -- first draft (root + category only) from the brief."""
    import json
    outline = llm.complete(ARCHITECT_PROMPT, [{"role": "user", "content": json.dumps(req.brief)}])
    is_valid, err = patch.validate_outline(outline)
    if not is_valid:
        return {"error": f"first draft failed validation: {err}", "outline": outline}
    return {"outline": outline}


@app.post("/api/critique")
def api_critique(req: CritiqueRequest):
    """Research & Critique, MODE 1 -- flags branches, researches, builds relationships."""
    critique = llm.complete_json(CRITIQUE_PROMPT, [{"role": "user", "content": req.outline}], use_web_search=True)
    return critique


@app.post("/api/refine")
def api_refine(req: RefineRequest):
    """
    Architect, MODE 2 -- targeted refine of one flagged branch (or a
    factual addition, when `question` is None). Applies the patch
    server-side and returns the whole updated outline.
    """
    import json
    payload = {"branch": req.branch, "question": req.question, "answer": req.answer}
    refined = llm.complete(ARCHITECT_PROMPT, [{"role": "user", "content": json.dumps(payload)}])

    try:
        pushback = json.loads(refined)
        if isinstance(pushback, dict) and pushback.get("push_back"):
            return {"pushback": pushback.get("reason", "Architect declined this expansion."), "outline": req.outline}
    except (json.JSONDecodeError, TypeError):
        pass  # normal case -- refined is markdown, not a push_back JSON object

    try:
        new_outline = patch.splice_branch(req.outline, req.branch, refined)
    except ValueError as e:
        return {"pushback": str(e), "outline": req.outline}
    return {"outline": new_outline}


@app.post("/api/edit")
def api_edit(req: EditRequest):
    """
    The user-initiated edit/delete channel (any branch, any time) --
    Critique MODE 2 validates, then the edit is applied server-side unless
    it's a first-pass "concern" the user hasn't confirmed past yet.
    """
    import json
    branch_span = patch.find_branch_span(req.outline, req.branch)
    if branch_span is None:
        return {"error": f"branch '{req.branch}' not found"}
    start, end, _level = branch_span
    branch_current_content = "\n".join(req.outline.splitlines()[start:end])

    requested_change = req.requested_change or f"Delete the '{req.branch}' branch entirely."
    payload = {"branch_current_content": branch_current_content, "requested_change": requested_change}
    verdict = llm.complete_json(CRITIQUE_PROMPT, [{"role": "user", "content": json.dumps(payload)}], use_web_search=True)

    if verdict.get("verdict") == "concern" and not req.override:
        # Surface the concern; the frontend re-calls with override=true if the user proceeds.
        return {"verdict": verdict, "applied": False, "outline": req.outline}

    try:
        if req.action == "delete":
            new_outline = patch.delete_branch(req.outline, req.branch)
        else:
            refined = llm.complete(ARCHITECT_PROMPT, [{"role": "user", "content": json.dumps({
                "branch": req.branch, "question": None, "answer": requested_change,
            })}])
            new_outline = patch.splice_branch(req.outline, req.branch, refined)
    except ValueError as e:
        return {"verdict": verdict, "applied": False, "outline": req.outline, "error": str(e)}

    return {"verdict": verdict, "applied": True, "overridden": req.override and verdict.get("verdict") == "concern",
            "outline": new_outline}


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "model": llm.MODEL,
        "openrouter_key_configured": bool(os.environ.get("OPENROUTER_API_KEY")),
    }


# Static frontend (public/index.html) -- mounted last so /api/* above still
# resolves first. On Vercel this mount is normally unreachable anyway (Vercel
# serves public/ directly from its CDN without invoking this function), but
# it's what makes `uvicorn app:app` also serve the frontend for local dev.
# Guarded because Vercel's Python function filesystem doesn't necessarily
# contain public/ at all, and StaticFiles() raises immediately if the
# directory is missing -- that would crash every route, not just this one,
# since this line runs at import time.
_public_dir = os.path.join(os.path.dirname(__file__), "public")
if os.path.isdir(_public_dir):
    app.mount("/", StaticFiles(directory=_public_dir, html=True), name="static")

