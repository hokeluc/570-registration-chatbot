"""Tests for the Minesflow track selection and prerequisite checker. No API key needed."""
import pytest

import schemas
import tools
from minesflow import planner

CS = "Computer Science"
EE = "Electrical Engineering"
AMS = "Applied Mathematics & Statistics"


def context(majors=(CS,), track="Data Science", completed=()):
    profile = schemas.StudentProfile(majors=list(majors), track=track,
                                     completed_courses=list(completed))
    return tools.ToolContext(profile=profile, request_id="t")


def check(code, completed=()):
    return planner.check_prerequisites(code, completed, tools._courses())


# ---------- track selection ----------

def test_profile_track_used_for_first_major():
    out = tools.get_flowchart(context())
    assert out["found"] and out["name"].endswith("CS + Data Science")


def test_profile_track_not_applied_to_another_major():
    out = tools.get_flowchart(context(), major=EE)
    assert out["found"] and out["name"] == "EE - Electrical Engineering - General Track"


def test_explicit_major_matching_profile_keeps_track():
    out = tools.get_flowchart(context(), major="computer science")
    assert out["name"].endswith("CS + Data Science")


def test_missing_track_without_general_lists_choices():
    out = tools.get_flowchart(context(majors=[AMS], track=None))
    assert out["found"] is False and "Statistics" in out["available_tracks"]


def test_missing_track_uses_general_and_says_so():
    out = tools.get_flowchart(context(track=None))
    assert out["found"] and "General plan" in out["note"]


def test_invalid_track_lists_choices():
    out = tools.get_flowchart(context(), track="Underwater Basketry")
    assert out["found"] is False and "Data Science" in out["available_tracks"]


def test_unknown_major_lists_choices():
    out = tools.get_flowchart(context(), major="Astrology")
    assert out["found"] is False and CS in out["available_majors"]


def test_major_without_flowchart():
    out = tools.get_flowchart(context(), major="Quantum Systems Engineering")
    assert out["found"] is False and "search_documents" in out["note"]


def test_no_major():
    assert tools.get_flowchart(context(majors=[], track=None))["found"] is False


def test_double_major_returns_first_and_names_second():
    out = tools.get_flowchart(context(majors=[CS, EE]))
    assert out["name"].startswith("CSCI") and EE in out["note"]


def test_second_major_on_request():
    out = tools.get_flowchart(context(majors=[CS, EE]), major=EE)
    assert out["name"].startswith("EE - ")


def test_flowchart_citation_has_date():
    ctx = context()
    tools.get_flowchart(ctx)
    assert [c.accessed for c in ctx.citations.values()] == [tools.MINESFLOW_ACCESSED]


# ---------- requirement parsing ----------

@pytest.mark.parametrize("text, completed, expected", [
    ("CSCI210", {"CSCI210"}, True),
    ("CSCI210", set(), False),
    ("CSCI220 OR CSCI262", {"CSCI262"}, True),
    ("(CSCI101 AND CSCI102) OR CSCI128", {"CSCI101"}, False),
    ("(CSCI101 AND CSCI102) OR CSCI128", {"CSCI101", "CSCI102"}, True),
    ("(CSCI101 AND CSCI102) OR CSCI128", {"CSCI128"}, True),
    ("EDNS151 OR (HNRS198A AND HNRS198B)", {"HNRS198A", "HNRS198B"}, True),
    ("HASS110 OR AP English score of 5", {"HASS110"}, True),
    ("HASS110 OR AP English score of 5", set(), None),
    ("precalculus", set(), None),
    ("junior standing (60CH)", set(), None),
    ("MN321", set(), None),
])
def test_evaluate_requirement(text, completed, expected):
    assert planner.evaluate_requirement(text, completed) is expected


def test_every_requirement_in_the_data_evaluates():
    for course in tools._courses().values():
        for req in course.get("prereqs", []) + course.get("coreqs", []):
            assert planner.evaluate_requirement(req, set()) in (False, None), req


# ---------- prerequisite checker ----------

def test_eligible():
    out = check("csci 306", ["CSCI 210", "csci262"])
    assert out["status"] == "eligible" and out["code"] == "CSCI306"


def test_missing_one_of_two():
    out = check("CSCI306", ["CSCI210"])
    assert out["status"] == "missing_prerequisites"
    assert out["prerequisites"] == [{"requirement": "CSCI210", "met": "yes"},
                                    {"requirement": "CSCI220 OR CSCI262", "met": "no"}]


def test_free_text_is_verify_not_guessed():
    assert check("MATH111")["status"] == "verify"


def test_corequisite_reported_separately():
    out = check("PHGN200", ["PHGN100"])
    assert out["status"] == "needs_corequisites"
    assert out["corequisites"] == [{"requirement": "MATH213 OR MATH223", "met": "no"}]


def test_later_course_flags_but_does_not_satisfy():
    out = check("MATH112", ["MATH213"])
    assert out["status"] == "missing_prerequisites"
    assert {"code": "MATH111", "implied_by": "MATH213"} in out["possibly_completed"]


def test_corequisite_typo_corrected():
    out = check("MATH225", ["MATH112", "CSCI128"])
    assert out["status"] == "eligible" and out["unrecognized_codes"] == []
    assert out["corequisites"] == [{"requirement": "CSCI128 OR CSCI102", "met": "yes",
                                    "corrected_from": "CSC128 OR CSCI102"}]


def test_design_typo_corrected_everywhere():
    courses = tools._courses()
    code = next(c for c, v in courses.items()
                if any("ENDS151" in r for r in v.get("prereqs", []) + v.get("coreqs", [])))
    out = check(code, ["EDNS151"])
    rows = out["prerequisites"] + out["corequisites"]
    assert any(r.get("corrected_from", "").startswith("ENDS151") and r["met"] == "yes"
               for r in rows)
    looked_up = tools.get_course(context(), code)
    assert "ENDS151" not in " ".join(looked_up["prereqs"] + looked_up["coreqs"])


def test_unrecognized_code_flagged():
    out = planner.check_prerequisites(
        "TEST101", [], {"TEST101": {"prereqs": ["ZZZZ999"], "coreqs": []}})
    assert out["unrecognized_codes"] == ["ZZZZ999"]


def test_already_completed():
    assert check("CSCI306", ["CSCI306"])["already_completed"] is True


def test_unknown_course_not_cited():
    ctx = context()
    assert tools.check_prerequisites(ctx, "CSCI999")["found"] is False
    assert ctx.citations == {}


def test_tool_registered_and_cites():
    ctx = context(completed=["CSCI210", "CSCI220"])
    out = tools.TOOLS["check_prerequisites"](ctx, code="CSCI306")
    assert out["status"] == "eligible"
    assert any("minesflow" in url for url in ctx.citations)
    assert "check_prerequisites" in [s["function"]["name"] for s in tools.TOOL_SCHEMAS]


# ---------- mistyped departments ----------

@pytest.mark.parametrize("typed, expected", [
    ("CSC128", "CSCI128"),     # missing letter
    ("ENDS151", "EDNS151"),    # swapped letters
    ("csc 306", "CSCI306"),
    ("MTAH111", "MATH111"),
    ("CSCI306", "CSCI306"),    # already right
    ("CBEN303", "CBEN303"),    # real department: not rewritten to CEEN303
    ("MNGN381", "MNGN381"),    # real department: not rewritten to MEGN381
    ("HNRS115", "HNRS115"),    # no close match
    ("CS128", "CS128"),        # two letters off
    ("FREE", "FREE"),          # placeholder
])
def test_resolve_code(typed, expected):
    assert planner.resolve_code(typed, tools._courses()) == expected


def test_ambiguous_match_left_alone():
    courses = {"ABCD101": {}, "ABCE101": {}}
    assert planner.resolve_code("ABC101", courses) == "ABC101"


def test_automatic_data_corrections_are_reviewed():
    """If a re-export changes this set, check each new correction before updating it."""
    courses = tools._courses()
    changed = {(code, planner.resolve_code(code, courses))
               for v in courses.values()
               for req in v.get("prereqs", []) + v.get("coreqs", [])
               for code in planner.COURSE_CODE_RE.findall(req)
               if planner.resolve_code(code, courses) != code}
    assert changed == {("CSC128", "CSCI128"), ("ENDS151", "EDNS151")}


def test_student_typos_understood_and_reported():
    out = check("CSC306", ["CSC210", "CSCI262"])
    assert out["status"] == "eligible" and out["code"] == "CSCI306"
    assert out["interpreted_codes"] == [{"typed": "CSC210", "read_as": "CSCI210"},
                                        {"typed": "CSC306", "read_as": "CSCI306"}]
    assert tools.get_course(context(), "CSC306")["interpreted_from"] == "CSC306"


def test_flowchart_counts_mistyped_completed_course():
    out = tools.get_flowchart(context(completed=["CSC128"]))
    assert any(c["code"] == "CSCI128" and c["completed"]
               for s in out["semesters"] for c in s["courses"])


def test_profile_update_corrects_additions_only():
    ctx = context()
    added = tools.propose_profile_update(ctx, "completed_courses", "add", "CSC 128", "x")
    tools.propose_profile_update(ctx, "completed_courses", "remove", "CSC128", "x")
    assert [u.value for u in ctx.profile_updates] == ["CSCI128", "CSC128"]
    assert "read as 'CSCI128'" in added["note"]


def test_unused_alternative_is_not_implied():
    # CSCI220 needs "CSCI358 OR MATH334"; completing it with CSCI358 says nothing about MATH334.
    done = {"MATH111", "MATH112", "MATH213", "CSCI128", "CSCI200", "CSCI358", "CSCI220"}
    assert "MATH334" not in planner._implied_courses(done, tools._courses())
