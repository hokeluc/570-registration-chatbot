"""Degree progress: turn a flowchart into requirement slots and fill them with completed courses.

Computer Science uses the official flowcharts (official_cs.json) for the catalog years they
cover. Everything else uses the Minesflow export.

Fill order: the student's own placements, courses named in the plan, focus area / listed
elective courses, CS electives, CAS electives, free electives. Anything left is reported as
unmatched so the student can say where it should go.
"""
import json
import re
from functools import lru_cache
from pathlib import Path

from minesflow import planner

HERE = Path(__file__).resolve().parent
OFFICIAL_PATH = HERE / "official_cs.json"
EXPORT_DIR = HERE / "minesflow_export"

CS_ELECTIVE_RE = re.compile(r"CSCI[45]\d\d[A-Z]?|MATH307|EENG383")
CS_ELECTIVE_PAIR = ("EDNS491", "EDNS492")  # together they count as one CS elective
CAS_COURSE_RE = re.compile(r"HASS([2-4])\d\d[A-Z]?")  # CAS electives are HASS courses
PARTIAL_KINDS = {"cas", "cs_elective", "elective", "free"}  # may be filled by several small courses
PLAN_CODES_RE = re.compile(r"[A-Z]{3,4}\d{3}[A-Z]?(/[A-Z]{3,4}\d{3}[A-Z]?)*")
PLACEHOLDERS = {"SW": ("S&W Elective", "manual"), "CAS_MID": ("CAS Mid-Level Elective", "cas"),
                "CAS_400": ("CAS 400-Level Elective", "cas"), "FREE": ("Free Elective", "free"),
                "CS_ELECTIVE": ("CS Elective", "cs_elective")}


@lru_cache(maxsize=1)
def official_data() -> dict:
    return json.loads(OFFICIAL_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _official_credits() -> dict:
    """course -> credits of the chart row listing it, for courses the course file lacks."""
    return {code: float(row.get("credits", 3))
            for layout in official_data()["layouts"] for track in layout["tracks"].values()
            for row in track["rows"] for code in row.get("courses", [])}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _slot(semester, code, title, credits, kind, options=(), also=None):
    return {"semester": semester, "code": code, "title": title, "credits": credits,
            "kind": kind, "options": list(options), "also": also}


# ---------------- plans ----------------

def _official_slots(layout, track):
    slots = []
    for year, term, entries in layout["semesters"]:
        semester = f"{year} {term}"
        for entry in entries:
            if entry.startswith("FOCUS"):
                number = int(entry.removeprefix("FOCUS"))
                row = track["rows"][number - 1]
                kind = "free" if row.get("free") else "cs_elective" if row.get("cs_elective") else "focus"
                title = row.get("area") or ("Free Elective" if kind == "free" else "CS Elective")
                slots.append(_slot(semester, f"Focus Area Course {number}", title,
                                   float(row.get("credits", 3)), kind, row.get("courses", []),
                                   row.get("also_prefix")))
                continue
            code, credits, title = entry.split("|")
            if code in PLACEHOLDERS:
                label, kind = PLACEHOLDERS[code]
                slots.append(_slot(semester, label, title, float(credits), kind))
            else:
                slots.append(_slot(semester, code, title, float(credits), "course", [code]))
    return slots


def _minesflow_slots(export):
    listed = sorted({c["code"] for bucket in (export.get("track_requirements") or {}).values()
                     for c in bucket["courses"] if PLAN_CODES_RE.fullmatch(c["code"])})
    slots = []
    for s in export["semesters"]:
        for c in s["courses"]:
            code, title = c["code"], c.get("title") or ""
            label = f"{code} {title}".upper()
            if PLAN_CODES_RE.fullmatch(code):
                kind, options = "course", code.split("/")
            elif "FREE" in label:
                kind, options = "free", []
            elif re.search(r"\bCAS|CULTURE", label):
                kind, options = "cas", []
            elif re.search(r"S&W|SUCCESS", label):
                kind, options = "manual", []
            else:
                kind, options = "elective", listed
            slots.append(_slot(f"{s['year']} {s['term']}", code, title,
                               _number(c.get("credits")), kind, options))
    return slots


def build_plan(choice: dict, catalog_year: str | None) -> dict:
    """choice is a successful planner.select_flowchart result."""
    data = official_data()
    notes = list(choice["notes"])
    export = json.loads((EXPORT_DIR / choice["file"]).read_text(encoding="utf-8"))
    plan = None

    if choice["major"] == data["major"]:
        layout = next((l for l in data["layouts"] if catalog_year in l["catalog_years"]), None)
        track = layout["tracks"].get(choice["track"]) if layout else None
        if track:
            plan = {"source": "official", "catalog_year": catalog_year,
                    "url": layout["catalog_years"][catalog_year],
                    "name": f"{export['name']} (official {catalog_year} flowchart)",
                    "slots": _official_slots(layout, track), "track_requirements": None}
            notes += track.get("notes", [])
            notes.append(f"CS electives: any CSCI 400 or 500 level course, MATH307 or EENG383; "
                         f"EDNS491 and EDNS492 together count as one. {planner.LEVEL_500_NOTE}")
        else:
            why = (f"The official {catalog_year} flowchart has no {choice['track']} track."
                   if layout else
                   f"No official flowchart is loaded for catalog year {catalog_year or 'unknown'}.")
            notes.append(f"{why} This uses Minesflow data, which may not match the student's "
                         "catalog year, and does not apply the CS elective rules. Confirm with "
                         "a CASA advisor.")

    if plan is None:
        plan = {"source": "minesflow", "catalog_year": None, "url": None, "name": export["name"],
                "slots": _minesflow_slots(export),
                "track_requirements": export.get("track_requirements")}
        notes.append("Minesflow holds one current snapshot; it is not specific to a catalog year.")
        if any(s["kind"] == "elective" for s in plan["slots"]):
            notes.append("Any course listed in the track data may fill an elective slot; per-area "
                         "limits are not checked.")

    for number, slot in enumerate(plan["slots"], 1):
        slot["id"] = f"R{number}"
    plan["notes"] = notes
    return plan


# ---------------- filling ----------------

def _cas_levels(slot) -> str:
    """First digits of the HASS course numbers a CAS slot accepts."""
    label = f"{slot['code']} {slot['title']}".upper()
    if "400" in label or "CAS4" in label:
        return "4"
    if "MID" in label or "CAS3" in label:
        return "23"
    return "234"  # the slot doesn't state a level


def _open_credits(slot, filled):
    """Credits still needed; 0 once the slot is satisfied."""
    used = filled.get(slot["id"])
    if not used:
        return slot["credits"] or 0.0
    if slot["kind"] not in PARTIAL_KINDS:
        return 0.0
    return max((slot["credits"] or 0.0) - sum(u["counted"] for u in used), 0.0)


def _is_open(slot, filled):
    return slot["id"] not in filled or _open_credits(slot, filled) > 0


def _fill(slot, filled, course, credits):
    needed = _open_credits(slot, filled)
    partial = slot["kind"] in PARTIAL_KINDS
    counted = min(needed, credits or 0.0) if partial else needed
    use = {"course": course, "counted": counted}
    match = planner.matching_code(course, slot["options"])
    if match and match != course:
        use["equivalent_to"] = match
    filled.setdefault(slot["id"], []).append(use)
    return counted


def _names(course):
    return [course, *planner.equivalents(course)]


def _match(slots, courses_left, accepts):
    """Maximum one-to-one matching of slots to courses (augmenting paths)."""
    taken = {}  # course -> slot index

    def place(i, seen):
        for course in courses_left:
            if course in seen or not accepts(slots[i], course):
                continue
            seen.add(course)
            if course not in taken or place(taken[course], seen):
                taken[course] = i
                return True
        return False

    # Slots with the fewest choices go first.
    for i in sorted(range(len(slots)), key=lambda i: len(slots[i]["options"])):
        place(i, set())
    return [(slots[i], course) for course, i in taken.items()]


def fill_plan(plan, completed_courses, courses, placements=()):
    """Return (filled: slot id -> uses, unmatched list, applied placements, rejected)."""
    completed = sorted({planner.resolve_code(c, courses) for c in completed_courses})
    credits = {c: _number(courses.get(c, {}).get("credits")) for c in completed}
    if plan["source"] == "official":
        for course in completed:
            if credits[course] is None:
                credits[course] = _official_credits().get(course)
    for slot in plan["slots"]:  # plan credits cover courses missing from the course file
        for option in slot["options"] if slot["kind"] == "course" else []:
            if option in credits and credits[option] is None:
                credits[option] = slot["credits"]
    for course in completed:  # old codes borrow the credits of an equivalent
        if credits[course] is None:
            credits[course] = next((n for e in planner.equivalents(course)
                                    if (n := _number(courses.get(e, {}).get("credits")))), None)
    named = {o for s in plan["slots"] if s["kind"] == "course" for o in s["options"]}
    left, duplicates = [], []
    for course in sorted(completed, key=lambda c: c not in named):  # keep the plan's own code
        twin = next((k for k in left if k in planner.equivalents(course)), None)
        if twin:
            duplicates.append({"course": course, "credits": credits[course],
                               "reason": f"equivalent to {twin}, which is already counted"})
        else:
            left.append(course)
    left.sort()
    filled, applied, rejected = {}, [], []
    by_id = {s["id"]: s for s in plan["slots"]}

    for p in placements:
        course = planner.resolve_code(str(p.get("course", "")), courses)
        slot = by_id.get(str(p.get("slot_id", "")).upper())
        if course not in left:
            problem = "not in the completed courses, or already placed"
        elif not slot:
            problem = "no such slot"
        elif not _is_open(slot, filled):
            problem = "that slot is already filled"
        elif slot["kind"] in PARTIAL_KINDS and credits[course] is None:
            problem = "its credits are unknown"
        else:
            _fill(slot, filled, course, credits[course])
            left.remove(course)
            applied.append({"course": course, "slot_id": slot["id"], "slot": slot["title"]})
            continue
        rejected.append({"course": course, "slot_id": p.get("slot_id"), "reason": problem})

    # 1. courses named in the plan
    for slot in plan["slots"]:
        if slot["kind"] == "course" and _is_open(slot, filled):
            course = next((o for o in slot["options"] if o in left), None) or next(
                (c for c in left if planner.matching_code(c, slot["options"])), None)
            if course:
                _fill(slot, filled, course, credits[course])
                left.remove(course)

    # 2. focus area requirements and listed electives (repeat so small courses can combine)
    while True:
        slots = [s for s in plan["slots"]
                 if s["kind"] in ("focus", "elective") and _is_open(s, filled)]
        usable = [c for c in left if credits[c] is None or credits[c] > 0]
        pairs = _match(slots, usable, lambda s, c: bool(planner.matching_code(c, s["options"]))
                       and (s["kind"] == "focus" or credits[c] is not None))
        if not pairs:
            break
        for slot, course in pairs:
            _fill(slot, filled, course, credits[course])
            left.remove(course)

    # 3. CS electives (official plans only have these slots)
    cs_slots = sorted((s for s in plan["slots"] if s["kind"] == "cs_elective"),
                      key=lambda s: bool(s["also"]))  # keep "or EENG 4xx" slots for last
    for slot in cs_slots:
        for course in list(left):
            if not _is_open(slot, filled):
                break
            eligible = any(CS_ELECTIVE_RE.fullmatch(c) or (
                slot["also"] and c.startswith(slot["also"])) for c in _names(course))
            if eligible and credits[course]:
                _fill(slot, filled, course, credits[course])
                left.remove(course)
    if all(c in left for c in CS_ELECTIVE_PAIR):
        slot = next((s for s in cs_slots if s["id"] not in filled), None)
        if slot:
            filled[slot["id"]] = [{"course": " + ".join(CS_ELECTIVE_PAIR),
                                   "counted": slot["credits"]}]
            left = [c for c in left if c not in CS_ELECTIVE_PAIR]

    # 4. CAS electives: HASS courses of the matching level
    cas_slots = sorted((s for s in plan["slots"] if s["kind"] == "cas"),
                       key=lambda s: len(_cas_levels(s)))  # slots with a stated level first
    for slot in cas_slots:
        for course in list(left):
            if not _is_open(slot, filled):
                break
            matches = filter(None, map(CAS_COURSE_RE.fullmatch, _names(course)))
            if any(m[1] in _cas_levels(slot) for m in matches) and credits[course]:
                _fill(slot, filled, course, credits[course])
                left.remove(course)

    # 5. free electives: credits carry over from one free slot to the next
    unmatched = duplicates
    for course in left:
        if credits[course] is None:
            unmatched.append({"course": course, "credits": None, "reason": "credits unknown"})
            continue
        remaining = credits[course]
        for slot in plan["slots"]:
            if remaining > 0 and slot["kind"] == "free" and _is_open(slot, filled):
                remaining -= _fill(slot, filled, course, remaining)
        if remaining == credits[course]:
            unmatched.append({"course": course, "credits": credits[course],
                              "reason": "does not fit any open requirement"})
    return filled, unmatched, applied, rejected


# ---------------- report ----------------

def progress_report(plan, completed_courses, courses, placements=()) -> dict:
    filled, unmatched, applied, rejected = fill_plan(plan, completed_courses, courses, placements)
    total = sum(s["credits"] or 0 for s in plan["slots"])
    open_total = sum(_open_credits(s, filled) for s in plan["slots"])
    done, remaining, listed, substitutions = [], [], set(), []
    for slot in plan["slots"]:
        if slot["id"] in filled:
            names = []
            for u in filled[slot["id"]]:
                names.append(u["course"])
                if "equivalent_to" in u:
                    kind = planner.equivalents(u["course"])[u["equivalent_to"]]
                    substitutions.append({"completed": u["course"],
                                          "counts_as": u["equivalent_to"], "type": kind})
                    names[-1] += f" (for {u['equivalent_to']})"
            done.append(f"{slot['id']} {slot['title']}: " + ", ".join(names))
        if not _is_open(slot, filled):
            continue
        row = {"slot_id": slot["id"], "semester": slot["semester"],
               "need": slot["code"] if slot["kind"] == "course" or slot["code"] == slot["title"]
               else f"{slot['code']}: {slot['title']}",
               "credits_remaining": _open_credits(slot, filled) if slot["credits"] is not None
               else "unknown"}
        if slot["kind"] == "focus":
            row["options"] = " ".join(slot["options"])
        elif slot["kind"] == "elective":
            listed.update(slot["options"])
        remaining.append(row)

    notes = list(plan["notes"])
    level_500 = sorted({planner.resolve_code(c, courses) for c in completed_courses
                        if planner.is_500_level(c)})
    if level_500:
        notes.append(f"{', '.join(level_500)}: {planner.LEVEL_500_NOTE}")
    if unmatched:
        notes.append("Ask the student where each unmatched course should go, then call again with "
                     "placements. Warn that it might not apply to the degree.")
    if any(s["kind"] == "cas" for s in plan["slots"]):
        notes.append("CAS slots are filled with HASS courses: 200-300 level for mid-level, 400 "
                     "level for 400-level. Confirm eligibility with a CASA advisor.")
    if any(s["kind"] == "manual" for s in plan["slots"]):
        notes.append("Success and Wellness slots are not filled automatically; use placements "
                     "if the student says which course fills one.")
    return {
        "found": True, "name": plan["name"], "source": plan["source"],
        "catalog_year": plan["catalog_year"],
        "credits": {"total_in_plan": total, "completed_toward_plan": total - open_total,
                    "remaining": open_total},
        "filled": done, "remaining": remaining, "substitutions": substitutions,
        **({"elective_options": " ".join(sorted(listed))} if listed else {}),
        "unmatched": unmatched, "placements_applied": applied, "placements_rejected": rejected,
        "notes": notes,
    }


def flowchart_view(plan, completed_courses, courses) -> dict:
    """Semester-by-semester view with completed slots marked."""
    filled = fill_plan(plan, completed_courses, courses)[0]
    semesters = {}
    for slot in plan["slots"]:
        row = {"code": slot["code"], "title": slot["title"], "credits": slot["credits"],
               "completed": not _is_open(slot, filled)}
        if slot["id"] in filled and (slot["kind"] != "course" or any(
                "equivalent_to" in u for u in filled[slot["id"]])):
            row["filled_by"] = [u["course"] for u in filled[slot["id"]]]
        if plan["source"] == "official" and slot["kind"] == "focus":
            row["options"] = " ".join(slot["options"])
        semesters.setdefault(slot["semester"], []).append(row)
    return {"found": True, "name": plan["name"], "source": plan["source"],
            "catalog_year": plan["catalog_year"],
            "semesters": [{"semester": k, "courses": v} for k, v in semesters.items()],
            "track_requirements": plan["track_requirements"], "note": " ".join(plan["notes"])}
