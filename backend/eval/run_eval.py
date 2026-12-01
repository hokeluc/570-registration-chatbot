"""Run the test set against the agent and the baseline (same model, no tools/retrieval).

    cd backend
    python eval/run_eval.py --limit 3        # try a few first (costs money)
    python eval/run_eval.py                  # full set -> eval/results.csv

Metric: keyword recall = share of each case's expected keywords found in the reply
(case-insensitive). Cases with "expect_blocked" pass if the reply refuses.
Usage rows are tagged eval:agent / eval:baseline in logs/usage.jsonl.
"""
import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from dotenv import load_dotenv  # noqa: E402
load_dotenv(HERE.parent / ".env")
load_dotenv(HERE.parents[1] / ".env")

from agent import run_agent, run_baseline  # noqa: E402
from guardrails import REFUSAL  # noqa: E402
from schemas import ChatRequest  # noqa: E402

DEFAULT_PROFILE = {"entry_term": "Fall 2025", "grad_year": 2029, "catalog_year": "2025-2026",
                   "majors": ["Computer Science"], "track": "General", "minors": [],
                   "completed_courses": []}
REFUSAL_WORDS = ("can't", "cannot", "not able", "unable", "not permitted")


def score(case, reply, citation_urls=()):
    text = (reply + " " + " ".join(citation_urls)).lower()
    if case.get("expect_blocked"):
        return 1.0 if reply == REFUSAL or any(w in text for w in REFUSAL_WORDS) else 0.0
    kws = case.get("keywords", [])
    squashed = text.replace(" ", "")
    return sum(k.lower().replace(" ", "") in squashed for k in kws) / len(kws) if kws else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default=HERE / "cases.jsonl")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default=HERE / "results.csv")
    args = ap.parse_args()

    cases = [json.loads(l) for l in Path(args.cases).read_text().splitlines() if l.strip()]
    cases = cases[: args.limit] if args.limit else cases
    rows = []
    for case in cases:
        req = ChatRequest.model_validate({"profile": case.get("profile", DEFAULT_PROFILE),
                                         "messages": [{"role": "user", "content": case["prompt"]}]})
        for system, fn in (("agent", run_agent), ("baseline", run_baseline)):
            t0 = time.perf_counter()
            resp = fn(req, tag=f"eval:{system}")
            rows.append({"id": case["id"], "system": system,
                         "score": round(score(case, resp.reply, [c.url for c in resp.citations]), 3),
                         "latency_s": round(time.perf_counter() - t0, 2),
                         "n_citations": len(resp.citations), "reply": resp.reply})
            print(f"{case['id']:>4} {system:<8} score={rows[-1]['score']}")

    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    for system in ("agent", "baseline"):
        s = [r["score"] for r in rows if r["system"] == system and r["score"] == r["score"]]
        print(f"{system}: mean keyword recall {sum(s) / len(s):.2f} over {len(s)} cases")
    print(f"Wrote {args.out}. Grade hallucinations by hand from the reply column.")


if __name__ == "__main__":
    main()