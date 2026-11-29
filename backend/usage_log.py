"""Usage log: one JSON line per model call with tokens, latency and cost.

Never logs message text (privacy plan). Summarize for the presentation with:
    python backend/usage_log.py
"""
import json
import os
import time
import uuid
from pathlib import Path

LOG_PATH = Path(os.environ.get("USAGE_LOG", Path(__file__).resolve().parent / "logs" / "usage.jsonl"))

# USD per 1M tokens. Set these in .env from the provider's pricing page.
PRICES = {
    "chat_in": float(os.environ.get("PRICE_INPUT_PER_1M", "0") or 0),
    "chat_out": float(os.environ.get("PRICE_OUTPUT_PER_1M", "0") or 0),
    "embed": float(os.environ.get("PRICE_EMBED_PER_1M", "0.02") or 0),  # text-embedding-3-small
}


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def log_call(*, request_id: str, kind: str, model: str, latency_s: float,
             input_tokens: int = 0, output_tokens: int = 0, tag: str = "") -> dict:
    if kind == "embedding":
        cost = input_tokens * PRICES["embed"] / 1e6
    else:
        cost = (input_tokens * PRICES["chat_in"] + output_tokens * PRICES["chat_out"]) / 1e6
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "request_id": request_id,
        "kind": kind,            # "chat" or "embedding"
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency_s": round(latency_s, 3),
        "cost_usd": round(cost, 6),
        "tag": tag,              # e.g. "eval:baseline" when run from the eval script
    }
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def summarize(path: Path = LOG_PATH) -> dict:
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []
    by_model: dict[str, dict] = {}
    for r in rows:
        m = by_model.setdefault(r["model"], {"calls": 0, "input_tokens": 0, "output_tokens": 0,
                                             "cost_usd": 0.0, "latency_s": 0.0})
        m["calls"] += 1
        m["input_tokens"] += r["input_tokens"]
        m["output_tokens"] += r["output_tokens"]
        m["cost_usd"] += r["cost_usd"]
        m["latency_s"] += r["latency_s"]
    for m in by_model.values():
        m["avg_latency_s"] = round(m.pop("latency_s") / m["calls"], 3)
        m["cost_usd"] = round(m["cost_usd"], 4)
    return {"requests": len({r["request_id"] for r in rows}), "calls": len(rows), "by_model": by_model}


if __name__ == "__main__":
    print(json.dumps(summarize(), indent=2))