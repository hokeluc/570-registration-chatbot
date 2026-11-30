"""Tests for official flowcharts, degree progress and credit totals. No API key needed."""
import json

import pytest

import schemas
import tools
from minesflow import planner, progress
from options import build_options

CS = "Computer Science"
DATA = progress.official_data()
ALL_OFFICIAL = [(year, track) for layout in DATA["layouts"]
                for year in layout["catalog_years"] for track in layout["tracks"]]


def context(completed=(), track="Data Science", year="2025-2026", majors=(CS,)):
    profile = schemas.StudentProfile(majors=list(majors), track=track, catalog_year=year,
                                     completed_courses=list(completed))
    return tools.ToolContext(profile=profile, request_id="t")


def remaining(completed=(), placements=None, **kw):
    return tools.get_remaining_courses(context(completed, **kw), placements=placements)


def filled_slot(report, course):
    return next(line for line in report["filled"] if course in line)


# ---------- the transcribed charts ----------

@pytest.mark.parametrize("year, track", ALL_OFFICIAL)
def test_official_plan_totals_128(year, track):
    out = remaining(year=year, track=track)
    assert out["source"] == "official" and out["catalog_year"] == year
    assert out["credits"] == {"total_in_plan": 128, "completed_toward_plan": 0, "remaining": 128}


def test_official_track_names_exist_in_options():
    cs = next(m for m in build_options()["majors"] if m["name"] == CS)
    for layout in DATA["layouts"]:
        assert set(layout["tracks"]) <= set(cs["tracks"])


def test_row_counts():
    old, new = DATA["layouts"]
    assert all(len(t["rows"]) == 10 for t in old["tracks"].values())
    assert all(len(t["rows"]) == 8 for t in new["tracks"].values())


def test_junior_fall_2025_data_science():
    out = tools.get_flowchart(context())
    fall = next(s for s in out["semesters"] if s["semester"] == "Junior Fall")
    assert [c["code"] for c in fall["courses"]] == [
        "Focus Area Course 2", "Focus Area Course 3", "MATH334", "MATH332", "CSCI306"]


def test_humanities_course_follows_catalog_year():
    new = json.dumps(tools.get_flowchart(context(year="2026-2027")))
    old = json.dumps(tools.get_flowchart(context(year="2024-2025")))
    assert "HASS215" in new and "HASS200" not in new
    assert "HASS200" in old and "HASS215" not in old


def test_official_citation():
    ctx = context()
    tools.get_flowchart(ctx)
    [c] = ctx.citations.values()
    assert c.catalog_year == "2025-2026" and c.url.endswith("2025-26-v1.1.pdf")


@pytest.mark.parametrize("year, track", [("2022-2023", "Data Science"), (None, "Data Science"),
                                         ("2024-2025", "Entrepreneurship & Innovation")])
def test_falls_back_to_minesflow_with_warning(year, track):
    out = remaining(year=year, track=track)
    assert out["source"] == "minesflow" and out["credits"]["total_in_plan"] == 128
    assert any("may not match" in n for n in out["notes"])


# ---------- filling order ----------

def test_named_course():
    out = remaining(["MATH111", "CSCI128"])
    assert out["credits"]["completed_toward_plan"] == 7
    assert not any(r["need"] == "MATH111" for r in out["remaining"])


def test_focus_course():
    out = remaining(["CSCI403"])
    assert "Databases" in filled_slot(out, "CSCI403")


def test_cs_elective_then_free():
    out = remaining(["CSCI445", "CSCI448"])
    assert "CS Elective" in filled_slot(out, "CSCI445")
    assert "Free Elective" in filled_slot(out, "CSCI448")


def test_non_elective_goes_to_free():
    assert "Free Elective" in filled_slot(remaining(["EBGN201"]), "EBGN201")


def test_focus_course_not_reused_as_cs_elective():
    out = remaining(["CSCI403"])
    assert sum("CSCI403" in line for line in out["filled"]) == 1


def test_second_course_for_same_area_becomes_cs_elective():
    out = remaining(["CSCI404", "CSCI423"])
    assert "Advanced Data Science Elective" in filled_slot(out, "CSCI404")
    assert "CS Elective" in filled_slot(out, "CSCI423")


def test_matching_fills_as_many_areas_as_possible():
    # CSCI470 fits Cognition or the additional course; CSCI534 fits the same two.
    out = remaining(["CSCI470", "CSCI534"], track="Robotics & Intelligent Systems")
    text = " | ".join(out["filled"])
    assert "Cognition:" in text and "Additional Perception" in text


def test_edns_pair_counts_once_as_cs_elective():
    out = remaining(["EDNS491", "EDNS492"])
    assert "CS Elective" in filled_slot(out, "EDNS491 + EDNS492")
    assert out["credits"]["completed_toward_plan"] == 3


def test_single_edns_course_is_free_elective():
    assert "Free Elective" in filled_slot(remaining(["EDNS491"]), "EDNS491")


def test_partial_credit():
    courses = tools._courses()
    small = next(c for c, v in courses.items()
                 if v.get("credits") == "1.0" and c.startswith("MNGN"))
    out = remaining([small])
    assert out["credits"]["completed_toward_plan"] == 1
    assert any(r["credits_remaining"] == 2 for r in out["remaining"])


def test_unmatched_when_free_slots_are_full():
    out = remaining(["EBGN201", "EBGN301", "EBGN305", "EBGN308"])
    assert [u["course"] for u in out["unmatched"]] == ["EBGN308"]
    assert any("placements" in n for n in out["notes"])


def test_unknown_course_unmatched():
    out = remaining(["ZZZZ999"])
    assert out["unmatched"][0]["reason"] == "credits unknown"


def test_typo_in_completed_course():
    assert "CSCI306" in filled_slot(remaining(["CSC306"]), "CSCI306")


# ---------- student placements ----------

def test_placement_applies_with_warning():
    slot = next(r for r in remaining()["remaining"] if r["need"] == "CSCI220")["slot_id"]
    ctx = context(["CSCI262"])
    out = tools.get_remaining_courses(ctx, placements=[{"course": "CSCI262", "slot_id": slot}])
    assert out["placements_applied"][0]["slot_id"] == slot
    assert not any(r["need"] == "CSCI220" for r in out["remaining"])
    assert any("might not apply" in w for w in ctx.warnings)


@pytest.mark.parametrize("placement, reason", [
    ({"course": "CSCI999", "slot_id": "R1"}, "not in the completed"),
    ({"course": "CSCI262", "slot_id": "R999"}, "no such slot"),
])
def test_bad_placement_rejected(placement, reason):
    out = remaining(["CSCI262"], placements=[placement])
    assert reason in out["placements_rejected"][0]["reason"]
    assert out["placements_applied"] == []


# ---------- other behaviour ----------

def test_500_level_note_everywhere():
    assert any("level override form" in n for n in remaining(["CSCI575"])["notes"])
    assert "level override form" in tools.get_course(context(), "CSCI575")["approval_note"]
    assert "level override form" in tools.check_prerequisites(context(), "CSCI575")["approval_note"]
    assert "approval_note" not in tools.get_course(context(), "CSCI306")


def test_other_major_uses_listed_electives():
    out = remaining(["MEGN451"], majors=["Mechanical Engineering"], track="Aerospace")
    assert out["source"] == "minesflow" and "MEGN451" in filled_slot(out, "MEGN451")
    assert "Free" not in filled_slot(out, "MEGN451")


@pytest.mark.parametrize("major", [m for m in build_options()["majors"] if m["tracks"]],
                         ids=lambda m: m["id"])
def test_every_flowchart_reports_and_fits_tool_limit(major):
    for track in major["tracks"]:
        for year in ("2024-2025", "2025-2026"):
            ctx = context(majors=[major["name"]], track=track, year=year)
            for result in (tools.get_remaining_courses(ctx), tools.get_flowchart(ctx)):
                assert result["found"]
                # agent.py cuts tool results off at 12000 characters
                assert len(json.dumps(result)) < 12000, (major["name"], track, year)


def test_tool_registered():
    assert "get_remaining_courses" in tools.TOOLS
    assert "get_remaining_courses" in [s["function"]["name"] for s in tools.TOOL_SCHEMAS]


def test_all_official_courses_look_like_codes():
    for layout in DATA["layouts"]:
        for track in layout["tracks"].values():
            for row in track["rows"]:
                for code in row.get("courses", []):
                    assert planner.COURSE_CODE_RE.fullmatch(code), code


def test_chart_course_missing_from_course_file_still_counts():
    assert "CSCI575" not in tools._courses()
    out = remaining(["CSCI575"], track="General")
    assert "CS Elective" in filled_slot(out, "CSCI575") and out["unmatched"] == []


# ---------- CAS electives ----------

@pytest.mark.parametrize("course, slot_title", [
    ("HASS226", "CAS Mid-Level"), ("HASS305", "CAS Mid-Level"), ("HASS401", "CAS 400-Level"),
])
def test_hass_course_fills_cas_slot_by_level(course, slot_title):
    courses = {course: {"credits": "3.0"}}
    plan_context = context([course])
    plan = tools._load_plan(plan_context, None, None)[0]
    out = progress.progress_report(plan, [course], courses)
    assert slot_title in filled_slot(out, course)


def test_extra_hass_courses_overflow_to_free():
    courses = {c: {"credits": "3.0"} for c in ("HASS401", "HASS402")}
    plan = tools._load_plan(context(), None, None)[0]
    out = progress.progress_report(plan, list(courses), courses)
    assert "CAS 400-Level" in filled_slot(out, "HASS401")
    assert "Free Elective" in filled_slot(out, "HASS402")


def test_required_hass_course_does_not_use_cas_slot():
    out = remaining(["HASS215", "HASS100"])
    assert not any("CAS" in line for line in out["filled"])


@pytest.mark.parametrize("major", [m for m in build_options()["majors"] if m["tracks"]],
                         ids=lambda m: m["id"])
def test_every_cas_slot_takes_hass(major):
    plan = tools._load_plan(context(majors=[major["name"]], track=major["tracks"][0]),
                            None, None)[0]
    for slot in plan["slots"]:
        if "CAS" in f"{slot['code']} {slot['title']}".upper().split():
            assert slot["kind"] == "cas", slot


def test_system_prompt_names_every_minesflow_tool():
    import agent
    for name in ("get_course", "check_prerequisites", "get_flowchart", "get_remaining_courses"):
        assert name in agent.SYSTEM_PROMPT
    agent.SYSTEM_PROMPT.format(today="2026-11-29", profile="x")  # no stray braces


def test_flowchart_for_another_catalog_year():
    ctx = context(year="2025-2026")
    older = tools.get_flowchart(ctx, catalog_year="2024-2025")
    own = tools.get_flowchart(ctx)
    assert "HASS200" in json.dumps(older) and "HASS215" in json.dumps(own)
    assert older["catalog_year"] == "2024-2025" and own["catalog_year"] == "2025-2026"
    assert [c.catalog_year for c in ctx.citations.values()] == ["2024-2025", "2025-2026"]
    assert ctx.profile.catalog_year == "2025-2026"  # the profile is not changed


def test_uncovered_catalog_year_says_so():
    out = tools.get_flowchart(context(), catalog_year="2022-2023")
    assert out["source"] == "minesflow" and "2022-2023" in out["note"]
