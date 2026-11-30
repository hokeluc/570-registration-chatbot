"""Structured logic over the Minesflow export: track selection and prerequisite checks.

Plain functions with no Flask or OpenAI dependencies at call time; backend/tools.py wraps
them as agent tools and adds citations.

Prerequisite format in combined_courses.json: every item in `prereqs` / `coreqs` is
required, and one item may hold alternatives, e.g. "CSCI220 OR CSCI262" or
"(CSCI101 AND CSCI102) OR CSCI128". Some items are free text ("junior standing"), which
is reported as "verify" and never guessed.
"""
import json
import re
from functools import lru_cache
from pathlib import Path

from options import build_options, resolve_track_file

# Date the export entered the repo (commit f5a7c03).
DATA_ACCESSED = "2026-11-25"

COURSE_CODE_RE = re.compile(r"[A-Z]{3,4}\d{3}[A-Z]?")
TOKEN_RE = re.compile(r"\(|\)|[^\s()]+")
LEVEL_500_NOTE = ("500-level courses always require approval, which must be requested with a "
                  "level override form.")

CODE_PARTS_RE = re.compile(r"([A-Z]+)(\d{3}[A-Z]?)")


def norm_code(code: str) -> str:
    return re.sub(r"[\s\-_]", "", code).upper()


def is_500_level(code: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{3,4}5\d\d[A-Z]?", norm_code(code)))


# ---------------- equivalent courses ----------------
# Two sources, both from catalog_equivalences.json (see export_equivalences.py): "Equivalent
# with" notes, and honors versions (same department and title apart from the word "Honors").
# Substitution works in both directions but is not chained through a third course.

EQUIVALENCES_PATH = Path(__file__).resolve().parent / "catalog_equivalences.json"


@lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads(EQUIVALENCES_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _equivalence_map() -> dict:
    """code -> {equivalent code: "honors" or "catalog"}"""
    out = {}

    def link(a, b, kind):
        for x, y in ((a, b), (b, a)):
            if x != y:
                out.setdefault(x, {}).setdefault(y, kind)

    titles = {}
    for code, info in catalog()["courses"].items():
        words = info["title"].upper().split()
        key = (re.match(r"[A-Z]+", code)[0], " ".join(w for w in words if w != "HONORS"))
        titles.setdefault(key, {True: [], False: []})["HONORS" in words].append(code)
    for group in titles.values():
        if len(group[True]) == 1 and len(group[False]) == 1:  # skip ambiguous groups
            link(group[True][0], group[False][0], "honors")
    for code, info in catalog()["courses"].items():
        for other in info["equivalent"]:
            link(code, other, "catalog")  # keeps "honors" if already linked
    return out


def equivalents(code: str) -> dict:
    return _equivalence_map().get(code, {})


def matching_code(course: str, options):
    """The option this course satisfies: itself, or else an equivalent, or None."""
    if course in options:
        return course
    return next((o for o in options if o in equivalents(course)), None)


def group_alternatives(requirements) -> list[str]:
    """Join separately listed equivalent courses ("MATH213", "MATH223") into one "OR" item."""
    out = []
    for req in requirements:
        for i, previous in enumerate(out):
            parts = previous.split(" OR ")
            if all(COURSE_CODE_RE.fullmatch(p) for p in parts) and any(
                    req in equivalents(p) for p in parts):
                out[i] = f"{previous} OR {req}"
                break
        else:
            out.append(req)
    return out


# ---------------- department typo correction ----------------

def _one_edit_apart(a: str, b: str) -> bool:
    """True if one inserted, deleted, changed or swapped-neighbour letter turns a into b."""
    if a == b:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return (a[i + 1:] == b[i:]            # extra letter in a
            or a[i:] == b[i + 1:]         # missing letter in a
            or a[i + 1:] == b[i + 1:]     # changed letter
            or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:]))  # swapped


def resolve_code(code: str, courses: dict) -> str:
    """Normalize a course code and fix a mistyped department when the meaning is unambiguous.

    A code is changed only if its department doesn't exist in the course file and exactly
    one course with the same number has a department one edit away. Real departments are
    never rewritten, because an unknown number there may be a retired course.
    """
    code = norm_code(code)
    parts = CODE_PARTS_RE.fullmatch(code)
    # A code the catalog knows, including old equivalent codes, is never a typo.
    if code in courses or code in catalog()["courses"] or equivalents(code) or not parts:
        return code
    dept, number = parts.groups()
    matches, departments = [], set()
    for known in courses:
        found = CODE_PARTS_RE.fullmatch(known)
        if found:
            departments.add(found[1])
            if found[2] == number and _one_edit_apart(dept, found[1]):
                matches.append(known)
    return matches[0] if dept not in departments and len(matches) == 1 else code


def correct_codes(requirement: str, courses: dict) -> str:
    """Apply resolve_code to every course code inside a requirement string."""
    return COURSE_CODE_RE.sub(lambda m: resolve_code(m[0], courses), requirement)


# ---------------- track selection ----------------

def select_flowchart(profile_majors, profile_track, major=None, track=None) -> dict:
    """Pick the flowchart file for a request.

    profile_track belongs to the first profile major only. Returns {"found": True, "file",
    "major", "track", "notes"} or {"found": False, "note", ...}.
    """
    first = profile_majors[0] if profile_majors else None
    requested = major or first
    if not requested:
        return {"found": False, "note": "No major given and none in the profile."}

    majors = {m["name"].casefold(): m for m in build_options()["majors"]}
    info = majors.get(requested.casefold())
    if not info:
        return {"found": False, "major": requested,
                "available_majors": [m["name"] for m in majors.values()],
                "note": "Unknown major. Use one of the available major names."}
    name, tracks = info["name"], info["tracks"]
    if not tracks:
        return {"found": False, "major": name,
                "note": "Minesflow has no flowchart for this major. Use search_documents instead."}

    if not track and first and name.casefold() == first.casefold():
        track = profile_track

    notes = []
    if track:
        chosen = next((t for t in tracks if t.casefold() == track.casefold()), None)
    elif "General" in tracks:
        chosen = "General"
        if len(tracks) > 1:
            notes.append(f"No track chosen, so this is the General plan. Other tracks: "
                         f"{', '.join(t for t in tracks if t != 'General')}.")
    else:
        chosen = tracks[0] if len(tracks) == 1 else None

    if not chosen:
        problem = f"No '{track}' track for {name}." if track else f"{name} needs a track."
        return {"found": False, "major": name, "track": track, "available_tracks": tracks,
                "note": f"{problem} Ask the student which of the available tracks they mean."}

    others = [m for m in profile_majors if m.casefold() != name.casefold()]
    if not major and others:
        notes.append(f"This is the plan for {name} only. The student also has: "
                     f"{', '.join(others)}. Call get_flowchart with that major to see its plan.")

    return {"found": True, "file": resolve_track_file(name, chosen), "major": name,
            "track": chosen, "notes": notes}


# ---------------- prerequisite checking ----------------
# Results are three-valued: True (met), False (not met), None (can't tell from the data).

def _all_of(values):
    if any(v is False for v in values):
        return False
    return None if any(v is None for v in values) else True


def _any_of(values):
    if any(v is True for v in values):
        return True
    return None if any(v is None for v in values) else False


def evaluate_requirement(text: str, completed: set[str]):
    """Evaluate one requirement string against completed course codes."""
    tokens = TOKEN_RE.findall(text)
    pos = 0

    def peek():
        return tokens[pos].upper() if pos < len(tokens) else None

    def take():
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def expr():
        values = [term()]
        while peek() == "OR":
            take()
            values.append(term())
        return _any_of(values)

    def term():
        values = [atom()]
        while peek() == "AND":
            take()
            values.append(atom())
        return _all_of(values)

    def atom():
        if peek() == "(":
            take()
            value = expr()
            if peek() != ")":
                raise ValueError("unbalanced parentheses")
            take()
            return value
        words = []
        while peek() not in (None, "AND", "OR", "(", ")"):
            words.append(take())
        if not words:
            raise ValueError("missing operand")
        code = norm_code(" ".join(words))
        if len(words) == 1 and COURSE_CODE_RE.fullmatch(code):
            return code in completed
        return None  # free text

    try:
        value = expr()
        return value if pos == len(tokens) else None
    except ValueError:
        return None


def _implied_courses(completed: set[str], courses: dict) -> dict[str, str]:
    """code -> a completed course whose prerequisite chain mentions that code."""
    implied = {}
    satisfied = completed | {e for c in completed for e in equivalents(c)}
    for done in sorted(completed):
        stack, seen = [done], set()
        while stack:
            for req in courses.get(stack.pop(), {}).get("prereqs", []):
                req = correct_codes(req, courses)
                codes = COURSE_CODE_RE.findall(req)
                if evaluate_requirement(req, satisfied) is True:
                    # Met by listed courses, so the other alternatives aren't implied.
                    codes = [c for c in codes if c in satisfied]
                for code in codes:
                    if code in seen:
                        continue
                    seen.add(code)
                    stack.append(code)
                    if code not in satisfied:
                        implied.setdefault(code, done)
    return implied


def check_prerequisites(code: str, completed_courses, courses: dict) -> dict:
    """Compare a course's prerequisites and corequisites with the completed courses.

    Strict: only listed courses count. Courses that a later completed course implies are
    flagged in "possibly_completed" so the student can confirm them.
    """
    typed, code = norm_code(code), resolve_code(code, courses)
    course = courses.get(code)
    if not course:
        return {"found": False, "code": code,
                "note": "Not in Minesflow data. Try search_documents with doc_type='course'.",
                **({"approval_note": LEVEL_500_NOTE} if is_500_level(code) else {})}
    resolved = {norm_code(c): resolve_code(c, courses) for c in completed_courses}
    completed = set(resolved.values())
    implied = _implied_courses(completed, courses)
    substitutes = {}  # code satisfied through an equivalent -> the completed course
    for done in sorted(completed):
        for other in equivalents(done):
            if other not in completed:
                substitutes.setdefault(other, done)
    satisfied = completed | set(substitutes)
    possibly, unrecognized, used = {}, set(), {}

    def check(requirements):
        rows = []
        originals = {correct_codes(r, courses): r for r in requirements}
        for req in group_alternatives(list(originals)):
            original = originals.get(req)  # None if equivalent items were joined
            value = evaluate_requirement(req, satisfied)
            if value is True and evaluate_requirement(req, completed) is not True:
                for c in COURSE_CODE_RE.findall(req):
                    if c in substitutes:
                        used[c] = substitutes[c]
            if value is not True:
                for c in COURSE_CODE_RE.findall(req):
                    if c in implied and c not in satisfied:
                        possibly[c] = implied[c]
                    if c not in courses and c not in completed:
                        unrecognized.add(c)
            row = {"requirement": req,
                   "met": {True: "yes", False: "no", None: "verify"}[value]}
            if original is None:
                row["note"] = "equivalent courses listed separately; either one counts"
            elif req != original:
                row["corrected_from"] = original
            rows.append(row)
        return rows

    prereqs = check(course.get("prereqs", []))
    coreqs = check(course.get("coreqs", []))
    pre, co = {r["met"] for r in prereqs}, {r["met"] for r in coreqs}
    if "no" in pre:
        status = "missing_prerequisites"
    elif "verify" in pre or "verify" in co:
        status = "verify"
    elif "no" in co:
        status = "needs_corequisites"  # allowed if taken in the same term or earlier
    else:
        status = "eligible"

    interpreted = {typed: code, **resolved}
    return {
        **({"approval_note": LEVEL_500_NOTE} if is_500_level(code) else {}),
        "interpreted_codes": [{"typed": t, "read_as": r}
                              for t, r in sorted(interpreted.items()) if t != r],
        "found": True, "code": code, "title": course.get("title"), "status": status,
        "already_completed": code in satisfied,
        **({"completed_as": substitutes[code]} if code in substitutes else {}),
        "substitutions": [{"required": r, "completed": c, "type": equivalents(c)[r]}
                          for r, c in sorted(used.items())],
        "prerequisites": prereqs, "corequisites": coreqs,
        "possibly_completed": [{"code": c, "implied_by": by} for c, by in sorted(possibly.items())],
        "unrecognized_codes": sorted(unrecognized),
        "note": "Based only on courses listed as completed, and assumes any minimum grade "
                "requirement was met. Corequisites may be taken in the same term. Unrecognized "
                "codes are not in the Minesflow course file (they may be old numbers or typos). "
                "Corequisite and prerequisite data should be confirmed in the catalog.",
    }
