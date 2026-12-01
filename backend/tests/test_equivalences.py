"""Tests for honors and catalog-equivalent course substitutions. No API key needed."""
import pytest

import schemas
import tools
from minesflow import planner


def context(completed=(), track="Data Science", year="2025-2026"):
    profile = schemas.StudentProfile(majors=["Computer Science"], track=track, catalog_year=year,
                                     completed_courses=list(completed))
    return tools.ToolContext(profile=profile, request_id="t")


def check(code, completed=()):
    return planner.check_prerequisites(code, completed, tools._courses())


@pytest.mark.parametrize("regular, other", [
    ("MATH112", "MATH122"), ("MATH213", "MATH223"), ("MATH225", "MATH235"),
    ("MATH332", "MATH342"), ("PHGN300", "PHGN310"), ("HASS100", "LAIS100"),
])
def test_pairs_work_both_ways(regular, other):
    assert other in planner.equivalents(regular) and regular in planner.equivalents(other)


def test_honors_pairs_are_reviewed():
    """If a catalog refresh changes this set, check each new pair before updating it."""
    pairs = {tuple(sorted((a, b))) for a, linked in planner._equivalence_map().items()
             for b, kind in linked.items() if kind == "honors"}
    # PHGN481/482/491/492 share one title, so that ambiguous group is deliberately unpaired.
    assert pairs == {("MATH112", "MATH122"), ("MATH213", "MATH223"),
                     ("MATH225", "MATH235"), ("MATH332", "MATH342")}, pairs


@pytest.mark.parametrize("old", ["CHEN201", "CHEN421", "EGGN453", "ESGN459", "LAIS305"])
def test_old_codes_not_rewritten_as_typos(old):
    assert planner.resolve_code(old, tools._courses()) == old


@pytest.mark.parametrize("done", ["MATH213", "MATH223"])
def test_math334_needs_only_one_corequisite(done):
    out = check("MATH334", ["CSCI128", done])
    assert out["status"] == "eligible"
    assert [r["requirement"] for r in out["corequisites"]] == ["MATH213 OR MATH223"]
    assert tools.get_course(context(), "MATH334")["coreqs"] == ["MATH213 OR MATH223"]


def test_unrelated_separate_requirements_still_both_required():
    assert planner.group_alternatives(["CSCI210", "CSCI220"]) == ["CSCI210", "CSCI220"]


def test_honors_satisfies_prerequisite_and_is_reported():
    courses = {"TEST101": {"prereqs": ["MATH213"], "coreqs": []}}
    out = planner.check_prerequisites("TEST101", ["MATH223"], courses)
    assert out["status"] == "eligible"
    assert out["substitutions"] == [{"required": "MATH213", "completed": "MATH223",
                                     "type": "honors"}]


def test_no_substitution_reported_when_requirement_met_directly():
    assert check("CSCI306", ["CSCI210", "CSCI262"])["substitutions"] == []


def test_equivalent_counts_as_already_completed():
    out = check("MATH213", ["MATH223"])
    assert out["already_completed"] and out["completed_as"] == "MATH223"


def test_honors_fills_flowchart_slot():
    ctx = context(["MATH223"])
    out = tools.get_remaining_courses(ctx)
    assert not any(r["need"] == "MATH213" for r in out["remaining"])
    assert out["substitutions"] == [{"completed": "MATH223", "counts_as": "MATH213",
                                     "type": "honors"}]
    assert out["credits"]["completed_toward_plan"] == 4
    assert "https://catalog.mines.edu/coursesaz/math/" in ctx.citations
    fall = next(s for s in tools.get_flowchart(ctx)["semesters"]
                if s["semester"] == "Sophomore Fall")
    row = next(c for c in fall["courses"] if c["code"] == "MATH213")
    assert row["completed"] and row["filled_by"] == ["MATH223"]


def test_both_versions_count_once():
    out = tools.get_remaining_courses(context(["MATH213", "MATH223"]))
    assert out["credits"]["completed_toward_plan"] == 4
    assert out["unmatched"][0]["course"] == "MATH223"
    assert "already counted" in out["unmatched"][0]["reason"]


def test_old_code_fills_named_and_cas_slots():
    out = tools.get_remaining_courses(context(["LAIS100", "LAIS305"]))
    text = " | ".join(out["filled"])
    assert "LAIS100 (for HASS100)" in text and "CAS Mid-Level Elective: LAIS305" in text


def test_catalog_citation_url_is_the_real_page():
    ctx = context()
    tools.get_course(ctx, "CSCI306")
    assert "https://catalog.mines.edu/coursesaz/compsci/" in ctx.citations
