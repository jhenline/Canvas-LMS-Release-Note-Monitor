import json
import sys
import types
from pathlib import Path

import config
import db
import parser as notes_parser
import summarizer

FIX = Path(__file__).parent / "fixtures"


def _features():
    post = json.loads((FIX / "668115.json").read_text())
    return notes_parser.parse_features(post["body"], post["discussionID"])


def test_openai_call_and_merge(monkeypatch):
    feats = _features()
    captured = {}

    class FakeResponses:
        def create(self, **kw):
            captured.update(kw)
            out = {"digest": "Turnitin EULA now enforced.",
                   "features": [{"key": feats[0]["feature_key"], "summary": "AI text",
                                 "impact": "high", "tags": ["Assignments"]}]}
            return types.SimpleNamespace(output_text=json.dumps(out))

    class FakeClient:
        def __init__(self, api_key):
            self.responses = FakeResponses()

    monkeypatch.setattr(config, "OPENAI_API_KEY", "test")
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=FakeClient))
    res = summarizer.summarize_post("Deploy", "", feats)
    assert res["ai"] and res["digest"].startswith("Turnitin")
    assert res["features"][0]["impact"] == "high"
    # features the model omitted fall back to Instructure text
    assert res["features"][1]["summary"].startswith("In the admin People")
    fmt = captured["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    assert captured["model"] == config.OPENAI_MODEL


def test_fallback_without_key(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    res = summarizer.summarize_post("Deploy", "", _features())
    assert not res["ai"] and len(res["features"]) == 5


def test_status_preserved_and_inherited(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    conn = db.connect()
    feats = _features()
    db.upsert_post(conn, {"id": 1, "title": "A", "post_type": "deploy", "release_date": "2027-01-13",
                          "url": "u", "date_inserted": "x", "date_updated": "x",
                          "availability": "", "body_html": ""})
    db.upsert_features(conn, 1, feats)
    fid = conn.execute("SELECT id FROM features WHERE name = 'Configuration Tab Renamed'").fetchone()[0]
    db.set_status(conn, [fid], "hidden")
    r = db.upsert_features(conn, 1, feats)                       # re-parse same post
    assert len(r["unchanged"]) == 5
    assert conn.execute("SELECT status FROM features WHERE id = ?", (fid,)).fetchone()[0] == "hidden"
    # same feature appearing in a later post inherits the hidden decision
    db.upsert_post(conn, {"id": 2, "title": "B", "post_type": "deploy", "release_date": "2027-01-27",
                          "url": "u", "date_inserted": "y", "date_updated": "y",
                          "availability": "", "body_html": ""})
    later = [dict(feats[2], feature_key="2:x")]
    db.upsert_features(conn, 2, later)
    assert conn.execute("SELECT status FROM features WHERE feature_key = '2:x'").fetchone()[0] == "hidden"
    # area rule
    db.add_hidden_area(conn, "Reports")
    assert conn.execute("SELECT status FROM features WHERE area = 'Reports'").fetchone()[0] == "hidden"
