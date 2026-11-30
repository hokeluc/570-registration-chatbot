"""Plan one or more future semesters from the open flowchart requirements.

Repeatedly takes the earliest requirement that can be added, up to a credit target.
Prerequisites must be met by completed or earlier planned courses; co-requisites may be in
the same semester. Each planned semester is assumed passed before the next. All credit
totals are calculated here, and nothing says whether a course will be offered.
"""
import re

from minesflow import planner, progress

DEFAULT_CREDITS = 15
MAX_CREDITS = 19
OVERAGE = 1        # a semester may run this many credits over the target
MAX_SEMESTERS = 20


def _course_of(slot, courses):
    """The specific course a slot calls for, or None if the student gets to choose."""
    if slot["kind"] == "course":
        return next((o for o in slot["options"] if o in courses), slot["options"][0])
    if slot["kind"] == "focus" and len(slot["options"]) == 1:
        return slot["options"][0]
    return None


def _with_equivalents(codes) -> set:
    return set(codes) | {e for c in codes for e in planner.equivalents(c)}


def _display(title: str) -> str:
    """Title-case the all-caps course titles, keeping roman numerals."""
    if not title.isupper():
        return title
    return re.sub(r"\b(Ii|Iii|Iv)\b", lambda m: m[0].upper(), title.title())


def _check(code, done, this_term, implied, courses, choices=frozenset()):
    """(why it can't be added or None, requirements the student should confirm)

    choices holds the options of elective slots planned earlier, where the student hasn't
    picked a course yet."""
    if code in implied:
        return f"{implied[code]} suggests it may already be completed; confirm", []
    if code not in courses:
        return None, ["prerequisites unknown"]
    have = _with_equivalents(done)
    together = have | _with_equivalents(this_term)
    confirm = []
    for kind, satisfied in (("prereqs", have), ("coreqs", together)):
        requirements = [planner.correct_codes(r, courses) for r in courses[code].get(kind, [])]
        for requirement in planner.group_alternatives(requirements):
            value = planner.evaluate_requirement(requirement, satisfied)
            if value is False and planner.evaluate_requirement(requirement, satisfied | choices):
                confirm.append(f"depends on your elective choice: {requirement}")
            elif value is False:
                label = "prerequisite" if kind == "prereqs" else "co-requisite"
                return f"needs {label} {requirement}", []
            if value is None:
                confirm.append(requirement)
    return None, confirm


def plan_semesters(plan, completed_courses, courses, planned=(), semesters=1,
                   target_credits=DEFAULT_CREDITS, placements=()) -> dict:
    """semesters=0 plans everything left. `planned` holds what was already planned in chat,
    which counts as passed: course codes, plus elective names as the table shows them (such
    as "Free Elective"; repeat a name once per slot) or slot ids (R6)."""
    target = max(1, min(int(target_credits or DEFAULT_CREDITS), MAX_CREDITS))
    wanted = MAX_SEMESTERS if semesters == 0 else max(1, min(int(semesters or 1), MAX_SEMESTERS))
    completed = {planner.resolve_code(c, courses) for c in completed_courses}
    slot_ids = {s["id"] for s in plan["slots"]}
    electives = [s for s in plan["slots"] if not _course_of(s, courses)]
    planned_ids, planned_names, planned_codes = set(), [], set()
    for entry in map(str, planned):
        names = {entry.strip().casefold()}
        if entry.upper() in slot_ids:
            planned_ids.add(entry.upper())
        elif any(names & {s["title"].casefold(), s["code"].casefold()} for s in electives):
            planned_names.append(entry.strip().casefold())
        else:
            planned_codes.add(planner.resolve_code(entry, courses))
    done = completed | planned_codes
    filled = progress.fill_plan(plan, sorted(done), courses, placements)[0]
    total = sum(s["credits"] or 0 for s in plan["slots"])
    before = total - sum(progress._open_credits(s, progress.fill_plan(
        plan, sorted(completed), courses, placements)[0]) for s in plan["slots"])
    for slot in plan["slots"]:
        if slot["id"] in planned_ids and progress._is_open(slot, filled):
            filled[slot["id"]] = [{"course": "planned",
                                   "counted": progress._open_credits(slot, filled)}]
    for name in planned_names:  # each mention fills one matching elective slot
        slot = next((s for s in electives if progress._is_open(s, filled)
                     and name in (s["title"].casefold(), s["code"].casefold())), None)
        if slot:
            filled[slot["id"]] = [{"course": "planned",
                                   "counted": progress._open_credits(slot, filled)}]
            planned_ids.add(slot["id"])
    implied = planner._implied_courses(done, courses)

    def open_slots():
        return [s for s in plan["slots"]
                if progress._is_open(s, filled) and progress._open_credits(s, filled) > 0]

    choices = set()  # options of elective slots planned in earlier terms

    def build_term(summer):
        items, codes, used, credits = [], set(), set(), 0.0
        candidates = [s for s in open_slots() if ("Summer" in s["semester"]) == summer]

        def fits(size):
            return summer or (credits < target and credits + size <= target + OVERAGE)

        def entry(slot, partner=None):
            """The table item for a slot if it can join this term, else None."""
            code, confirm = _course_of(slot, courses), []
            if slot["id"] in used or code in codes:
                return None
            if code:
                with_codes = codes | {partner} if partner else codes
                blocked, confirm = _check(code, done, with_codes, implied, courses, choices)
                if blocked:
                    return None
                name = courses.get(code, {}).get("title") or slot["title"]
            else:
                name = slot["title"]
            return {"slot_id": slot["id"], "course": code or slot["code"], "name": name,
                    "credits": progress._open_credits(slot, filled), "confirm": confirm,
                    "code": code, "options": [] if code else slot["options"]}

        def next_group():
            """The earliest requirement that can be added, alone or with a co-requisite."""
            for slot in candidates:
                alone = entry(slot)
                if alone:
                    if fits(alone["credits"]):
                        return [alone]
                    continue
                code = _course_of(slot, courses)
                for other in candidates if code else []:  # two courses that need each other
                    other_code = _course_of(other, courses)
                    if other is slot or not other_code:
                        continue
                    pair = [entry(slot, other_code), entry(other, code)]
                    if all(pair) and fits(pair[0]["credits"] + pair[1]["credits"]):
                        return pair
            return None

        while group := next_group():
            for item in group:
                used.add(item["slot_id"])
                if item["code"]:
                    codes.add(item["code"])
                items.append(item)
                credits += item["credits"]
        return {"summer": summer, "credits": credits, "items": items, "codes": codes}

    terms = []
    while len(terms) < wanted and open_slots():
        # Summer courses are planned when they come next on the chart, or when nothing else fits.
        summer_next = "Summer" in open_slots()[0]["semester"]
        term = build_term(summer_next)
        if not term["items"]:
            term = build_term(not summer_next)
        if not term["items"]:
            break
        terms.append(term)
        done |= term["codes"]
        for item in term["items"]:
            choices.update(_with_equivalents(item["options"]))
            filled.setdefault(item["slot_id"], []).append(
                {"course": item["course"], "counted": item["credits"]})

    leftover = []
    if semesters == 0:
        for slot in open_slots():
            code = _course_of(slot, courses)
            reason = (_check(code, done, set(), implied, courses, choices)[0] if code else None)
            leftover.append({"course": code or slot["code"],
                             "reason": reason or "did not fit the credit limit"})
    return _report(plan, terms, leftover, total, before, target, sorted(planned_codes),
                   sorted(planned_ids))


def _report(plan, terms, leftover, total, completed_credits, target, planned_codes,
            planned_ids) -> dict:
    lines = ["| Planned semester | Course | Name | Credits |", "|---|---|---|---|"]
    number, options, scheduled = 0, {}, 0.0
    for term in terms:
        if term["summer"]:
            label = "Summer"
        else:
            number += 1
            label = f"Semester {number}"
        for item in term["items"]:
            name = _display(item["name"])
            if item["confirm"]:
                name += f" (confirm: {'; '.join(item['confirm'])})"
            course = item["course"] if item["course"] != item["name"] else "Your choice"
            lines.append(f"| {label} | {course} | {name} | {item['credits']:g} |")
            if item["options"]:
                options[f"{item['course']} ({item['name']})"] = " ".join(item["options"])
        lines.append(f"| **{label} total** | | | **{term['credits']:g}** |")
        scheduled += term["credits"]
    after = total - completed_credits - scheduled
    summary = {"plan_total": total, "completed": completed_credits, "in_this_table": scheduled,
               "remaining_after_table": after}
    notes = ["Semesters are numbered from the student's next one. These are flowchart-based "
             "suggestions, not a guarantee that any course will be offered. Confirm with a "
             "CASA advisor.",
             "Each planned semester assumes the earlier ones are passed with any minimum grade."]
    if planned_codes or planned_ids:
        notes.append("Counted as passed because they were planned earlier in the chat: "
                     f"{', '.join(planned_codes + planned_ids)}.")
    to_confirm = sorted({f"{i['course']}: {'; '.join(i['confirm'])}"
                         for t in terms for i in t["items"] if i["confirm"]})
    check = ("Already done: every course in this table was checked against completed courses "
             "plus earlier planned semesters (co-requisites may be in the same semester).")
    check += (f" Not verifiable, so confirm: {' | '.join(to_confirm)}." if to_confirm
              else " No conflicts and nothing left to confirm.")
    return {"found": True, "prerequisite_check": check,
            "name": plan["name"], "source": plan["source"],
            "catalog_year": plan["catalog_year"], "target_credits": target,
            "table": "\n".join(lines), "credit_summary": summary,
            "elective_slot_ids": [i["slot_id"] for t in terms for i in t["items"]
                                  if not planner.COURSE_CODE_RE.fullmatch(i["course"])],
            "elective_options": options, "not_scheduled": leftover,
            "notes": notes + plan["notes"]}
