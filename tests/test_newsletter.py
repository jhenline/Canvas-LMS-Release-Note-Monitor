import json
from pathlib import Path

import pytest

import config
import db
import newsletter
import parser as notes_parser
import summarizer

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    c = db.connect()
    post = json.loads((FIX / "668115.json").read_text())
    db.upsert_post(c, {"id": post["discussionID"], "title": post["name"], "post_type": "deploy",
                       "release_date": "2027-01-13", "url": "https://example.test/post",
                       "date_inserted": "x", "date_updated": "x", "availability": "", "body_html": ""})
    db.upsert_features(c, post["discussionID"],
                       notes_parser.parse_features(post["body"], post["discussionID"]))
    c.commit()
    return c


def ids(c, *names):
    return [c.execute("SELECT id FROM features WHERE name = ?", (n,)).fetchone()[0] for n in names]


def test_migration_adds_columns_to_old_db(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA.split("CREATE TABLE IF NOT EXISTS newsletter_issues")[0])
    old.close()
    monkeypatch.setattr(config, "DB_PATH", path)
    c = db.connect()
    cols = {r["name"] for r in c.execute("PRAGMA table_info(features)")}
    assert {"newsletter", "newsletter_issue_id"} <= cols


def test_draft_render_links_and_escaping(conn, monkeypatch):
    a, b = ids(conn, "Turnitin EULA Enforcement", "Configuration Tab Renamed")
    db.set_newsletter(conn, [a, b], True)
    queue = db.newsletter_queue(conn)

    def fake(name, instructions, user_input, schema):
        assert name == "newsletter_draft" and "faculty" in instructions
        keys = schema["properties"]["items"]["items"]["properties"]["key"]["enum"]
        assert keys == [str(a), str(b)] or keys == [str(b), str(a)]
        return {"subject": "Canvas updates", "preheader": "What's new",
                "intro": "Here is what's new <script>alert(1)</script>",
                "items": [{"key": str(a), "title": "Turnitin Agreement", "body": "Students must accept.",
                           "link_text": "Read more about Turnitin"}],   # model skipped item b
                "closing": "Questions? Contact us."}

    monkeypatch.setattr(config, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(summarizer, "openai_json", fake)
    d = newsletter.draft(queue)
    assert '<a href="https://example.test/post#turnitin-eula-enforcement-instructor-student">' in d["html"]
    assert "<script>" not in d["html"] and "&lt;script&gt;" in d["html"]
    assert "Configuration Tab Renamed" in d["html"]          # skipped item still included
    assert "Read more about Turnitin (https://example.test/post#" in d["text"]
    assert d["subject"] == "Canvas updates"


def test_no_key_raises(conn, monkeypatch):
    db.set_newsletter(conn, ids(conn, "Configuration Tab Renamed"), True)
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    with pytest.raises(newsletter.NewsletterError):
        newsletter.draft(db.newsletter_queue(conn))


def test_queue_to_sent_lifecycle(conn):
    a, b, c3 = ids(conn, "Turnitin EULA Enforcement", "Configuration Tab Renamed", "Question Bank File Links")
    db.set_newsletter(conn, [a, b], True)
    issue = db.save_draft(conn, subject="S", preheader="P", html="<p>x</p>", text="x",
                          model="m", feature_ids=[a, b])
    db.set_newsletter(conn, [c3], True)                  # queued after drafting: stays queued
    assert db.mark_issue_sent(conn, issue) == 2
    rows = {r["id"]: (r["newsletter"], r["newsletter_issue_id"])
            for r in conn.execute("SELECT id, newsletter, newsletter_issue_id FROM features")}
    assert rows[a] == ("sent", issue) and rows[b] == ("sent", issue)
    assert rows[c3] == ("queued", None)
    assert db.get_draft(conn) is None
    db.set_newsletter(conn, [a], False)                  # unqueue doesn't erase sent history
    assert conn.execute("SELECT newsletter FROM features WHERE id = ?", (a,)).fetchone()[0] == "sent"
    with pytest.raises(ValueError):
        db.mark_issue_sent(conn, issue)


def test_reparse_keeps_newsletter_fields(conn):
    (a,) = ids(conn, "Turnitin EULA Enforcement")
    db.set_newsletter(conn, [a], True)
    post = json.loads((FIX / "668115.json").read_text())
    db.upsert_features(conn, post["discussionID"],
                       notes_parser.parse_features(post["body"], post["discussionID"]))
    assert conn.execute("SELECT newsletter FROM features WHERE id = ?", (a,)).fetchone()[0] == "queued"


def test_sanitize_editor_html():
    dirty = ('<div>Hello <b onclick="x()">bold</b></div><script>alert(1)</script>'
             '<h3 style="color:red">Title</h3><a href="javascript:alert(1)">bad</a>'
             '<a href="https://ok.test/a" target="_blank">ok</a><span style="x">s</span><img src=x>')
    out = newsletter.sanitize(dirty)
    assert "<script" not in out and "onclick" not in out and "style=" not in out and "<img" not in out
    assert "<p>Hello <b>bold</b></p>" in out and "<h3>Title</h3>" in out
    assert '<a>bad</a>' in out and '<a href="https://ok.test/a">ok</a>' in out
    assert "<span" not in out


def test_queued_features_cannot_be_dismissed(conn):
    a, b = ids(conn, "Turnitin EULA Enforcement", "Configuration Tab Renamed")
    db.set_newsletter(conn, [a], True)
    assert db.set_status(conn, [a, b], "hidden") == [a]          # queued one skipped
    st = dict(conn.execute("SELECT id, status FROM features WHERE id IN (?, ?)", (a, b)).fetchall())
    assert st[a] == "new" and st[b] == "hidden"
    assert db.set_status(conn, [a], "interested") == []          # other statuses still fine
    # area rule doesn't dismiss queued features
    area = conn.execute("SELECT area FROM features WHERE id = ?", (a,)).fetchone()[0]
    db.set_status(conn, [a], "new")
    db.add_hidden_area(conn, area)
    assert conn.execute("SELECT status FROM features WHERE id = ?", (a,)).fetchone()[0] == "new"
    # queueing a dismissed feature un-dismisses it
    db.set_newsletter(conn, [b], True)
    assert conn.execute("SELECT status FROM features WHERE id = ?", (b,)).fetchone()[0] == "new"
