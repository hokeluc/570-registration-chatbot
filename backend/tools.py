"""Tools the agent can call, plus their OpenAI function schemas.

- search_documents        Milvus-lite vector store (Person 2's store.db)
- get_course              Minesflow combined_courses.json (prereqs, coreqs, credits)
- get_flowchart           Minesflow semester plan for a major/track
- propose_profile_update  queue a change the student must Accept in the UI
- add_warning             show a red callout above the reply

The Minesflow tools here are a simple first version so the backend works end to end.
Person 3 can extend or replace them; keep the same names/return shape if possible.

Every tool returns a JSON-able dict. Tools record citations / updates / warnings on the
ToolContext, so the agent builds the response from what tools actually returned, not
from what the model claims.
"""
import json
import os
import re
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from options import resolve_track_file
from schemas import Citation, ProfileUpdate, StudentProfile
from usage_log import log_call

HERE = Path(__file__).resolve().parent
EXPORT_DIR = HERE / "minesflow" / "minesflow_export"
STORE_PATH = Path(os.environ.get("VECTOR_STORE_PATH", HERE / "vector_store" / "store.db"))
SCRAPE_REPORT = HERE / "vector_store" / "scrape_report.json"
COLLECTION = "chatbot"
EMBED_MODEL = os.environ.get("EMBED_MODEL", "text-embedding-3-small")
MINESFLOW_URL = "https://minesflow.com"
MINESFLOW_ACCESSED = os.environ.get("MINESFLOW_ACCESSED")  # ISO date the export was run, if known
MAX_CHUNK_CHARS = 2500  # keep tool results (and cost) small
CITE_MARGIN = float(os.environ.get("CITE_MARGIN", "0.1"))  # keep results within this of the best score
MAX_RESULTS = int(os.environ.get("MAX_SEARCH_RESULTS", "3"))  # most results returned (and cited) per search


@dataclass
class ToolContext:
    profile: StudentProfile
    request_id: str
    citations: dict[str, Citation] = field(default_factory=dict)  # keyed by URL (dedupe)
    # Search results the model may cite, by source id ("S1", "S2", ...). Only the ids the
    # model lists in its SOURCES_USED line become citations (see agent.py).
    candidates: dict[str, Citation] = field(default_factory=dict)
    profile_updates: list[ProfileUpdate] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def cite(self, c: Citation):
        self.citations.setdefault(c.url, c)

    def add_candidate(self, c: Citation) -> str:
        for sid, existing in self.candidates.items():
            if existing.url == c.url:
                return sid
        sid = f"S{len(self.candidates) + 1}"
        self.candidates[sid] = c
        return sid


# ---------------- clients (lazy so tests and /api/options work without them) ----------------

@lru_cache(maxsize=1)
def openai_client():
    from openai import OpenAI
    key = os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI-API-KEY")
    if not key:
        raise RuntimeError("Set OPENAI_API_KEY in .env")
    return OpenAI(api_key=key)


@lru_cache(maxsize=1)
def milvus_client():
    from pymilvus import MilvusClient
    client = MilvusClient(str(STORE_PATH))
    client.load_collection(COLLECTION)  # store.db was saved "released"; search needs it loaded
    return client


def embed(text: str, request_id: str) -> list[float]:
    t0 = time.perf_counter()
    resp = openai_client().embeddings.create(input=text, model=EMBED_MODEL)
    log_call(request_id=request_id, kind="embedding", model=EMBED_MODEL,
             latency_s=time.perf_counter() - t0,
             input_tokens=getattr(resp.usage, "prompt_tokens", 0) or 0)
    return resp.data[0].embedding


# ---------------- data helpers ----------------

@lru_cache(maxsize=1)
def _scrape_info() -> dict[str, dict]:
    """url -> {"accessed": ISO date, "modified_is_real": bool} from scrape_report.json."""
    out = {}
    if not SCRAPE_REPORT.exists():
        return out
    for r in json.loads(SCRAPE_REPORT.read_text()):
        m = re.search(r"_(\d{2})(\d{2})(\d{4})Scraped", r.get("file", ""))
        out[r["url"]] = {
            "accessed": f"{m.group(3)}-{m.group(1)}-{m.group(2)}" if m else None,
            "modified_is_real": r.get("modified_source") not in (None, "scrape_date"),
        }
    return out


@lru_cache(maxsize=1)
def _courses() -> dict:
    return json.loads((EXPORT_DIR / "combined_courses.json").read_text())


def _norm_code(code: str) -> str:
    return re.sub(r"[\s\-_]", "", code).upper()


# ---------------- tools ----------------

def search_documents(ctx: ToolContext, query: str, doc_type: str | None = None, k: int = 5) -> dict:
    k = max(1, min(int(k), 8))
    vec = embed(query, ctx.request_id)
    kwargs = {"filter": f'doc_type == "{doc_type}"'} if doc_type in {"course", "advising", "policy", "program"} else {}
    hits = milvus_client().search(
        collection_name=COLLECTION, data=[vec], limit=k,
        output_fields=["chunk", "url", "title", "modified", "heading_path", "doc_type"], **kwargs,
    )[0]
    scrape = _scrape_info()
    results = []
    for h in hits:
        e = h.get("entity", h)
        url = e.get("url", "")
        info = scrape.get(url, {})
        results.append({
            "title": e.get("title") or url, "url": url, "section": e.get("heading_path"),
            "last_updated": e.get("modified") if info.get("modified_is_real", True) else None,
            "accessed": info.get("accessed"),
            "score": round(float(h.get("distance", 0)), 3),
            "text": (e.get("chunk") or "")[:MAX_CHUNK_CHARS],
        })
    results.sort(key=lambda r: r["score"], reverse=True)  # COSINE metric: higher = more similar
    # Keep only strong matches: within CITE_MARGIN of the best score, at most MAX_RESULTS.
    # Weak matches are dropped before the model sees them, so they can't become citations.
    if results:
        best = results[0]["score"]
        results = [r for r in results if r["score"] >= best - CITE_MARGIN][:MAX_RESULTS]
    for r in results:
        r["source_id"] = ctx.add_candidate(Citation(title=r["title"], url=r["url"],
                                                    last_updated=r["last_updated"], accessed=r["accessed"]))
    return {"results": results}


def get_course(ctx: ToolContext, code: str) -> dict:
    code = _norm_code(code)
    course = _courses().get(code)
    if not course:
        return {"found": False, "code": code,
                "note": "Not in Minesflow data. Try search_documents with doc_type='course'."}
    prefix = re.match(r"[A-Z]+", code).group(0).lower()
    ctx.cite(Citation(title=f"{code} – Minesflow course data", url=f"{MINESFLOW_URL}/#{code}",
                      accessed=MINESFLOW_ACCESSED))
    ctx.cite(Citation(title=f"{prefix.upper()} courses – Mines catalog",
                      url=f"https://catalog.mines.edu/coursesaz/{prefix}/"))
    return {"found": True, "code": code, **{k: course.get(k) for k in
            ("title", "credits", "prereqs", "coreqs", "postreqs", "desc")}}


def get_flowchart(ctx: ToolContext, major: str | None = None, track: str | None = None) -> dict:
    major = major or (ctx.profile.majors[0] if ctx.profile.majors else None)
    track = track or ctx.profile.track or "General"
    if not major:
        return {"found": False, "note": "No major given and none in the profile."}
    fname = resolve_track_file(major, track)
    if not fname:
        return {"found": False, "major": major, "track": track,
                "note": "No Minesflow flowchart for this major/track. Use search_documents instead."}
    plan = json.loads((EXPORT_DIR / fname).read_text())
    ctx.cite(Citation(title=f"{plan['name']} – Minesflow flowchart",
                      url=f"{MINESFLOW_URL}/#{fname.removesuffix('.json')}",
                      accessed=MINESFLOW_ACCESSED))
    done = {_norm_code(c) for c in ctx.profile.completed_courses}
    semesters = [{
        "semester": f"{s['year']} {s['term']}",
        "courses": [{"code": c["code"], "title": c.get("title"), "credits": c.get("credits"),
                     "completed": _norm_code(c["code"]) in done} for c in s["courses"]],
    } for s in plan["semesters"]]
    return {"found": True, "name": plan["name"], "semesters": semesters,
            "track_requirements": plan.get("track_requirements"),
            "note": "Minesflow holds one current snapshot; it is not specific to a catalog year."}


def propose_profile_update(ctx: ToolContext, field: str, op: str, value, reason: str) -> dict:
    if field == "grad_year" and str(value).isdigit():
        value = int(value)
    try:
        upd = ProfileUpdate(field=field, op=op, value=value, reason=reason)
    except ValidationError as e:
        return {"ok": False, "error": e.errors()[0]["msg"]}
    if upd.field == "completed_courses":
        upd.value = _norm_code(str(upd.value))
    ctx.profile_updates.append(upd)
    return {"ok": True, "note": "The student will be asked to accept or reject this change."}


def add_warning(ctx: ToolContext, message: str) -> dict:
    ctx.warnings.append(message[:300])
    return {"ok": True}


TOOLS = {
    "search_documents": search_documents,
    "get_course": get_course,
    "get_flowchart": get_flowchart,
    "propose_profile_update": propose_profile_update,
    "add_warning": add_warning,
}


def _fn(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required,
                       "additionalProperties": False}}}


TOOL_SCHEMAS = [
    _fn("search_documents",
        "Semantic search over public Mines web pages (catalog, registrar, CASA, department pages). "
        "Use for degree requirements, minors, policies, advising, course descriptions and anything "
        "not in Minesflow. Results include last_updated dates.",
        {"query": {"type": "string", "description": "Search query in plain words"},
         "doc_type": {"type": "string", "enum": ["course", "advising", "policy", "program"],
                      "description": "Optional filter"},
         "k": {"type": "integer", "description": "Number of results, 1-8 (default 5)"}},
        ["query"]),
    _fn("get_course",
        "Look up one course in Minesflow data: title, credits, prerequisites, corequisites, "
        "and courses it unlocks.",
        {"code": {"type": "string", "description": "Course code, e.g. CSCI306"}}, ["code"]),
    _fn("get_flowchart",
        "Get the semester-by-semester flowchart for a major and track from Minesflow. "
        "Defaults to the student's profile. Marks courses the student has completed.",
        {"major": {"type": "string"}, "track": {"type": "string"}}, []),
    _fn("propose_profile_update",
        "Propose a change to the student's profile (e.g. they said they took a course). "
        "The student must accept it; never assume it was applied. List fields (completed_courses, "
        "majors, minors) use op add/remove; other fields use op set.",
        {"field": {"type": "string", "enum": ["completed_courses", "majors", "minors", "track",
                                              "catalog_year", "grad_year", "entry_term"]},
         "op": {"type": "string", "enum": ["add", "remove", "set"]},
         "value": {"type": "string"},
         "reason": {"type": "string", "description": "Short reason shown to the student"}},
        ["field", "op", "value", "reason"]),
    _fn("add_warning",
        "Show a warning above your reply. Use when sources disagree, when information may be "
        "out of date, or when you are guessing (e.g. whether a course will be offered).",
        {"message": {"type": "string"}}, ["message"]),
]