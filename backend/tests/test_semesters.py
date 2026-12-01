"""Tests for multi-semester planning. No API key needed."""
import json
import re

import pytest

import agent
import schemas
import tools
from minesflow import planner, semesters
from options import build_options

CS = "Computer Science"
FIRST = ["CHGN121", "HASS100", "MATH111", "CSM101", "CSCI128"]
USER_CASE = FIRST + ["MATH112", "CSCI200"]


def context(completed=(), track="Data Science", year="2025-2026", major=CS):
    profile = schemas.StudentProfile(majors=[major], track=track, catalog_year=year,
                                     completed_courses=list(completed))
    return tools.ToolContext(profile=profile, request_id="t")


def run(completed=(), count=1, target=None, planned=None, **kw):
    return tools.plan_semesters(context(completed, **kw), semesters=count,
                                target_credits=target, planned=planned)


def rows(out):
    """[(semester label, course, credits)] from the table, without total rows."""
    found = []
    for line in out["table"].splitlines()[2:]:
        label, course, _, credits = [c.strip() for c in line.strip("|").split("|")]
        if not label.startswith("**"):
            found.append((label, course, float(credits)))
    return found


def courses_in(out, label=None):
    return [c for s, c, _ in rows(out) if label in (None, s)]


def totals(out):
    return [float(x) for x in re.findall(r"total\*\* \| \| \| \*\*([\d.]+)\*\*", out["table"])]


def test_first_semester():
    out = run()
    assert courses_in(out) == FIRST and totals(out) == [15]
    assert "(confirm: precalculus)" in out["table"]
    assert "| Planned semester | Course | Name | Credits |" in out["table"]


def test_corequisite_joins_same_semester():
    names = courses_in(run(FIRST))
    assert {"PHGN100", "MATH112"} <= set(names)


def test_planned_course_counts_as_passed():
    assert "PHGN200" not in courses_in(run(USER_CASE))
    out = run(USER_CASE, planned=["PHGN100"])
    assert "PHGN200" in courses_in(out) and "PHGN100" not in courses_in(out)
    assert any("planned earlier" in n for n in out["notes"])


def test_second_semester_builds_on_first():
    out = run(USER_CASE, count=2)
    first, second = courses_in(out, "Semester 1"), courses_in(out, "Semester 2")
    assert "PHGN100" in first and "PHGN200" in second
    assert not (set(first) & set(second)) - {"Your choice"}


def test_planned_elective_slot_not_repeated():
    first = run(USER_CASE)
    assert first["elective_slot_ids"]
    later = run(USER_CASE, planned=first["elective_slot_ids"])
    assert not set(first["elective_slot_ids"]) & set(later["elective_slot_ids"])


def test_planned_elective_names_from_the_table():
    # Later chat turns only have the earlier table's text, not the slot ids.
    before = run(USER_CASE)["credit_summary"]
    after = run(USER_CASE, planned=["S&W Elective"])
    assert "S&W Elective" not in after["table"]
    assert after["credit_summary"]["completed"] == before["completed"]
    twice = run(USER_CASE, count=0, planned=["Free Elective", "Free Elective"])
    assert twice["table"].count("Free Elective") == 1


def test_long_plan_fits_in_chat_history():
    # schemas.ChatTurn rejects history messages over 8000 characters
    for major in build_options()["majors"]:
        for track in major["tracks"]:
            table = run(count=0, major=major["name"], track=track)["table"]
            assert len(table) < 6000, (major["name"], track, len(table))


def test_plan_says_it_was_checked():
    out = run(USER_CASE, count=0)
    assert out["prerequisite_check"].startswith("Already done")
    assert "CSM202: prerequisites unknown" in out["prerequisite_check"]


def test_check_prerequisites_counts_planned_courses():
    ctx = context(USER_CASE)
    assert tools.check_prerequisites(ctx, "PHGN200")["status"] == "missing_prerequisites"
    out = tools.check_prerequisites(ctx, "PHGN200", planned=["PHGN100", "MATH213"])
    assert out["status"] == "eligible" and out["assumed_passed"] == ["PHGN100", "MATH213"]
    assert ctx.profile.completed_courses == USER_CASE  # the profile is not changed


def test_totals_add_up():
    out = run(USER_CASE, count=0)
    by_semester = {}
    for label, _, credits in rows(out):
        by_semester.setdefault(label, []).append(credits)
    assert totals(out) == [sum(v) for v in by_semester.values()]
    summary = out["credit_summary"]
    assert summary["in_this_table"] == sum(totals(out))
    assert (summary["completed"] + summary["in_this_table"] + summary["remaining_after_table"]
            == summary["plan_total"] == 128)


@pytest.mark.parametrize("year", ["2024-2025", "2025-2026"])
@pytest.mark.parametrize("track", ["General", "Data Science", "Computer Engineering", "Business",
                                   "Robotics & Intelligent Systems", "Space"])
def test_rest_of_degree_is_complete_and_valid(track, year):
    out = run(count=0, track=track, year=year)
    assert out["not_scheduled"] == [], out["not_scheduled"]
    assert out["credit_summary"]["remaining_after_table"] == 0
    done = set()
    for label in dict.fromkeys(s for s, _, _ in rows(out)):
        term = {c for c in courses_in(out, label) if c in tools._courses()}
        flagged = {line.split("|")[2].strip() for line in out["table"].splitlines()
                   if "depends on your elective choice" in line}
        for code in term - flagged:  # prerequisites must come from earlier terms
            status = planner.check_prerequisites(code, done, tools._courses())
            assert status["status"] != "missing_prerequisites", (label, code)
        done |= term
    # "Summer" is the only repeated label, so each term above is a single semester.
    assert courses_in(out).count("CSCI370") == 1


def test_regular_semesters_respect_credit_limit():
    out = run(count=0, target=12)
    for line in out["table"].splitlines():
        if line.startswith("| **Semester"):
            assert float(line.split("**")[-2]) <= 12 + semesters.OVERAGE


def test_summer_course_has_its_own_term():
    out = run(count=0)
    assert courses_in(out, "Summer") == ["CSCI370"]


def test_implied_course_not_scheduled():
    assert "MATH111" not in courses_in(run(["MATH213"]))


@pytest.mark.parametrize("major", [m for m in build_options()["majors"] if m["tracks"]],
                         ids=lambda m: m["id"])
def test_every_flowchart_plans_and_fits_tool_limit(major):
    for track in major["tracks"]:
        out = run(count=0, major=major["name"], track=track)
        assert out["found"] and rows(out), (major["name"], track)
        # agent.py cuts tool results off at 12000 characters
        assert len(json.dumps(out)) < 12000, (major["name"], track, len(json.dumps(out)))


def test_mutual_corequisites_scheduled_together():
    out = run(count=0, major="Metallurgical and Materials Engineering", track="General")
    for label in dict.fromkeys(s for s, _, _ in rows(out)):
        term = courses_in(out, label)
        assert ("MTGN310" in term) == ("MTGN310L" in term)
    assert {"MTGN310", "MTGN310L"} <= set(courses_in(out))


def test_course_depending_on_a_choice_is_flagged_not_blocked():
    out = run(count=0, track="Computer Engineering", year="2024-2025")
    assert "EENG284" in courses_in(out)
    assert "depends on your elective choice" in out["table"]


def test_title_numerals():
    assert "Calculus For Scientists And Engineers III" in run(USER_CASE)["table"]


def test_registered_and_in_prompt():
    assert "plan_semesters" in tools.TOOLS
    assert "plan_semesters" in [s["function"]["name"] for s in tools.TOOL_SCHEMAS]
    assert "plan_semesters" in agent.SYSTEM_PROMPT
    agent.SYSTEM_PROMPT.format(today="2026-11-29", profile="x")
