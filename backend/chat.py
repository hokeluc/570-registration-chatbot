"""POST /api/chat. See docs/api-contract.md. Never logs message text."""
import logging

from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from agent import run_agent
from schemas import ChatRequest

log = logging.getLogger(__name__)
bp = Blueprint("chat", __name__)


@bp.post("/api/chat")
def chat():
    try:
        req = ChatRequest.model_validate(request.get_json(force=True, silent=True) or {})
    except ValidationError as e:
        return jsonify({"error": "Invalid request", "details": [err["msg"] for err in e.errors()]}), 400
    try:
        resp = run_agent(req)
    except Exception as e:
        log.error("chat failed: %s", type(e).__name__)  # type only, no message text
        return jsonify({"error": "The assistant is unavailable right now. Please try again."}), 502
    return jsonify(resp.model_dump(exclude_none=True))