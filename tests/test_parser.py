import json
from pathlib import Path

import parser as notes_parser

FIX = Path(__file__).parent / "fixtures"


def load(pid):
    return json.loads((FIX / f"{pid}.json").read_text())


def test_release_notes_features():
    post = load(667859)
    feats = notes_parser.parse_features(post["body"], post["discussionID"])
    names = [f["name"] for f in feats]
    assert len(feats) == 4
    assert "Practice Quiz Type in New Quizzes" in names
    rubric = next(f for f in feats if f["area"] == "Rubrics")
    assert rubric["audience"] == "Admin, Instructor, TA, Student"
    assert rubric["section"] == "Other Updates"
    assert all(f["section"] != "Change Log" for f in feats)


def test_deploy_notes_metadata():
    post = load(668115)
    feats = notes_parser.parse_features(post["body"], post["discussionID"])
    assert len(feats) == 5
    eula = feats[0]
    assert eula["name"] == "Turnitin EULA Enforcement"
    assert eula["audience"] == "Instructor, Student"
    assert eula["feature_option"] == "Document Processor"
    assert eula["affected_areas"] == "Assignments"
    assert eula["summary_raw"].startswith("When users open an assignment")
    # alias "Affected Canvas Areas" -> affected_areas
    assert feats[1]["affected_areas"] == "Admin People, Admin Courses"
    assert "embedExternal" not in feats[1]["details_html"]
    assert len({f["feature_key"] for f in feats}) == 5


def test_change_log_fallback():
    post = load(666816)
    feats = notes_parser.parse_features(post["body"], post["discussionID"])
    assert len(feats) == 3
    assert any("Multi-Factor" in f["name"] for f in feats)


def test_post_helpers():
    assert notes_parser.classify_post("Canvas Deploy Notes (2027-01-13)") == "deploy"
    assert notes_parser.classify_post("Canvas Release Notes (2026-12-19)") == "release"
    assert notes_parser.classify_post("Canvas Portfolio Release Notes (2026-09-19)") == "portfolio"
    assert notes_parser.release_date_from_title("Canvas Deploy Notes (2027-01-13)") == "2027-01-13"
    assert notes_parser.release_date_from_title("Change Log", "2026-08-12T00:00:00") == "2026-08-12"
    assert notes_parser.split_audience("Configuration Tab Renamed- Admin") == ("Configuration Tab Renamed", "Admin")
    assert notes_parser.split_audience("Pre-release Thing") == ("Pre-release Thing", "")


def test_notice_suffix():
    core, notice = notes_parser.split_notice("Restore User Feature- Admin [Delayed as of 2026-11-20]")
    assert notice == "Delayed as of 2026-11-20"
    assert notes_parser.split_audience(core) == ("Restore User Feature", "Admin")


def test_details_exclude_metadata_table():
    post = load(668115)
    eula = notes_parser.parse_features(post["body"], post["discussionID"])[0]
    assert "Subaccount Configuration" not in eula["details_html"]
    assert "Subaccount Configuration" not in eula["full_text"]
    assert "Summary" in eula["details_html"]
