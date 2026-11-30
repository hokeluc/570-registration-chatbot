"""Tools the agent can call, plus their OpenAI function schemas.

- search_documents        Milvus-lite vector store (Person 2's store.db)
- get_course              Minesflow combined_courses.json (prereqs, coreqs, credits)
- get_flowchart           semester plan for a major/track (official CS chart or Minesflow)
- get_remaining_courses   degree progress: credits and requirements still open
- plan_semesters          table of suggested courses for one or more future semesters
- check_prerequisites     compare a course's prerequisites with completed courses
- propose_profile_update  queue a change the student must Accept in the UI
- add_warning             show a red callout above the reply

Track selection and prerequisite checks live in minesflow/planner.py; flowchart plans and
degree progress live in minesflow/progress.py.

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

from minesflow import planner, progress, semesters as semester_planner
from schemas import Citation, ProfileUpdate, StudentProfile
from usage_log import log_call

HERE = Path(__file__).resolve().parent
EXPORT_DIR = HERE / "minesflow" / "minesflow_export"
STORE_PATH = Path(os.environ.get("VECTOR_STORE_PATH", HERE / "vector_store" / "store.db"))
SCRAPE_REPORT = HERE / "vector_store" / "scrape_report.json"
COLLECTION = "chatbot"
EMBED_MODEL = os.environ.get("EMBED_MODEL", "text-embedding-3-small")
MINESFLOW_URL = "https://minesflow.com"
# ISO date of the Minesflow export, shown in citations
MINESFLOW_ACCESSED = os.environ.get("MINESFLOW_ACCESSED") or planner.DATA_ACCESSED
MAX_CHUNK_CHARS = 2500  # keep tool results (and cost) small
CITE_MARGIN = float(os.environ.get("CITE_MARGIN", "1"))  # keep results within this of the best score
MAX_RESULTS = int(os.environ.get("MAX_SEARCH_RESULTS", "5"))  # most results returned (and cited) per search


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


_norm_code = planner.norm_code


def _resolve_code(code: str) -> str:
    return planner.resolve_code(code, _courses())


def _cite_course(ctx: ToolContext, code: str):
    ctx.cite(Citation(title=f"{code} – Minesflow course data", url=f"{MINESFLOW_URL}/#{code}",
                      accessed=MINESFLOW_ACCESSED))
    _cite_catalog(ctx, code)


def _cite_catalog(ctx: ToolContext, code: str):
    """Cite the department's catalog course page (its address isn't just the course prefix)."""
    prefix = re.match(r"[A-Z]+", code).group(0)
    data = planner.catalog()
    if prefix in data["sources"]:
        ctx.cite(Citation(title=f"{prefix} courses – Mines catalog", url=data["sources"][prefix],
                          accessed=data["accessed"]))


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
    typed, code = _norm_code(code), _resolve_code(code)
    course = _courses().get(code)
    if not course:
        return {"found": False, "code": code,
                "note": "Not in Minesflow data. Try search_documents with doc_type='course'.",
                **({"approval_note": planner.LEVEL_500_NOTE} if planner.is_500_level(code) else {})}
    _cite_course(ctx, code)
    out = {"found": True, "code": code, **{k: course.get(k) for k in
           ("title", "credits", "prereqs", "coreqs", "postreqs", "desc")}}
    for k in ("prereqs", "coreqs"):
        out[k] = planner.group_alternatives(
            [planner.correct_codes(r, _courses()) for r in out[k] or []])
    out["equivalent_courses"] = planner.equivalents(code)
    if typed != code:
        out["interpreted_from"] = typed
    if planner.is_500_level(code):
        out["approval_note"] = planner.LEVEL_500_NOTE
    return out


def check_prerequisites(ctx: ToolContext, code: str, planned: list[str] | None = None) -> dict:
    result = planner.check_prerequisites(
        code, [*ctx.profile.completed_courses, *(planned or [])], _courses())
    if planned:
        result["assumed_passed"] = planned
    if result["found"]:
        _cite_course(ctx, result["code"])
        for swap in result["substitutions"]:
            _cite_catalog(ctx, swap["required"])
    return result


def _load_plan(ctx: ToolContext, major: str | None, track: str | None,
               catalog_year: str | None = None):
    """(plan, None) with its citation recorded, or (None, error result)."""
    choice = planner.select_flowchart(ctx.profile.majors, ctx.profile.track, major, track)
    if not choice["found"]:
        return None, choice
    plan = progress.build_plan(choice, catalog_year or ctx.profile.catalog_year)
    if plan["source"] == "official":
        ctx.cite(Citation(title=f"CS {plan['catalog_year']} Curriculum Flowchart", url=plan["url"],
                          catalog_year=plan["catalog_year"],
                          accessed=progress.official_data()["accessed"]))
    else:
        ctx.cite(Citation(title=f"{plan['name']} – Minesflow flowchart",
                          url=f"{MINESFLOW_URL}/#{choice['file'].removesuffix('.json')}",
                          accessed=MINESFLOW_ACCESSED))
    return plan, None


def get_flowchart(ctx: ToolContext, major: str | None = None, track: str | None = None,
                  catalog_year: str | None = None) -> dict:
    plan, error = _load_plan(ctx, major, track, catalog_year)
    if error:
        return error
    return progress.flowchart_view(plan, ctx.profile.completed_courses, _courses())


def get_remaining_courses(ctx: ToolContext, major: str | None = None, track: str | None = None,
                          placements: list[dict] | None = None) -> dict:
    plan, error = _load_plan(ctx, major, track)
    if error:
        return error
    result = progress.progress_report(plan, ctx.profile.completed_courses, _courses(),
                                      placements or [])
    for swap in result["substitutions"]:
        _cite_catalog(ctx, swap["counts_as"])
    for p in result["placements_applied"]:
        add_warning(ctx, f"{p['course']} was counted toward {p['slot']} because you asked. It "
                         "might not apply to your degree; confirm with your CASA advisor.")
    return result


def plan_semesters(ctx: ToolContext, major: str | None = None, track: str | None = None,
                   semesters: int = 1, target_credits: int | None = None,
                   planned: list[str] | None = None,
                   placements: list[dict] | None = None) -> dict:
    plan, error = _load_plan(ctx, major, track)
    if error:
        return error
    return semester_planner.plan_semesters(
        plan, ctx.profile.completed_courses, _courses(), planned or [], semesters,
        target_credits, placements or [])


def propose_profile_update(ctx: ToolContext, field: str, op: str, value, reason: str) -> dict:
    if field == "grad_year" and str(value).isdigit():
        value = int(value)
    try:
        upd = ProfileUpdate(field=field, op=op, value=value, reason=reason)
    except ValidationError as e:
        return {"ok": False, "error": e.errors()[0]["msg"]}
    note = "The student will be asked to accept or reject this change."
    if upd.field == "completed_courses":
        typed = _norm_code(str(upd.value))
        # Only additions are corrected: a removal has to match what the profile holds.
        upd.value = _resolve_code(typed) if upd.op == "add" else typed
        if upd.value != typed:
            note += f" '{typed}' was read as '{upd.value}'; tell the student."
    ctx.profile_updates.append(upd)
    return {"ok": True, "note": note}


def add_warning(ctx: ToolContext, message: str) -> dict:
    ctx.warnings.append(message[:300])
    return {"ok": True}


TOOLS = {
    "search_documents": search_documents,
    "get_course": get_course,
    "get_flowchart": get_flowchart,
    "get_remaining_courses": get_remaining_courses,
    "plan_semesters": plan_semesters,
    "check_prerequisites": check_prerequisites,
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
        "Get the semester-by-semester flowchart for a major and track (official flowchart for "
        "Computer Science, otherwise Minesflow). "
        "Defaults to the student's first major and track. Marks courses the student has "
        "completed. If found is false, it may list available_tracks to choose from. To compare "
        "catalog years, call it once for each year.",
        {"major": {"type": "string"}, "track": {"type": "string"},
         "catalog_year": {"type": "string",
                          "description": "e.g. 2024-2025; defaults to the student's"}}, []),
    _fn("get_remaining_courses",
        "Degree progress for the student: credits completed and remaining, requirements still "
        "open by semester, and completed courses that don't fit. Use for 'what do I have left', "
        "'how many credits' or 'where am I on my flowchart'. Only pass placements when the "
        "student has said where a course should count.",
        {"major": {"type": "string"}, "track": {"type": "string"},
         "placements": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["course", "slot_id"],
             "properties": {"course": {"type": "string"},
                            "slot_id": {"type": "string", "description": "e.g. R12"}}}}},
        []),
    _fn("plan_semesters",
        "Plan future semesters: returns a ready-made table with courses, semesters and credit "
        "totals. Use for 'what should I take next', 'the semester after', a particular "
        "upcoming term, or 'plan the rest of my degree'.",
        {"major": {"type": "string"}, "track": {"type": "string"},
         "semesters": {"type": "integer",
                       "description": "How many to plan (default 1); 0 for the rest of the degree"},
         "target_credits": {"type": "integer", "description": "Only if the student asks"},
         "planned": {"type": "array", "items": {"type": "string"},
                     "description": "Everything already planned earlier in this chat, counted "
                                    "as passed: course codes, and for elective rows the name "
                                    "shown in the table (e.g. 'Free Elective', once per row)"},
         "placements": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["course", "slot_id"],
             "properties": {"course": {"type": "string"},
                            "slot_id": {"type": "string"}}}}},
        []),
    _fn("check_prerequisites",
        "Check whether the student can take a course: compares its prerequisites and "
        "corequisites with the completed courses in their profile. Use for 'can I take X' or "
        "'what am I missing for X'. Report 'verify' items as unconfirmed. Not for checking a "
        "plan_semesters table, which is already checked.",
        {"code": {"type": "string", "description": "Course code, e.g. CSCI306"},
         "planned": {"type": "array", "items": {"type": "string"},
                     "description": "Courses planned before this one in the chat, to count as "
                                    "passed"}},
        ["code"]),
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