#!/usr/bin/env python3
"""Local dashboard for browsing release-note features and marking them Interested / Hidden.

Run:  python app.py   then open http://localhost:5050
"""
from __future__ import annotations

import csv
import io
import json

from flask import Flask, Response, abort, jsonify, render_template, request

import config
import db
import newsletter

app = Flask(__name__)
app.json.sort_keys = False  # keep metadata rows in Instructure's order


def _feature_json(r) -> dict:
    d = dict(r)
    d["tags"] = json.loads(d.pop("tags_json") or "[]")
    d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
    d.pop("content_hash", None)
    return d


@app.get("/")
def index():
    return render_template("dashboard.html")


@app.get("/api/features")
def api_features():
    conn = db.connect()
    try:
        return jsonify({
            "features": [_feature_json(r) for r in db.all_features(conn)],
            "posts": [dict(r) for r in db.all_posts(conn)],
            "hidden_areas": db.hidden_areas(conn),
            "tags": config.TAGS,
            "issues": {r["id"]: (r["sent_at"] or "")[:10] for r in db.list_issues(conn)},
        })
    finally:
        conn.close()


def _ids(data) -> list[int]:
    ids = data.get("ids") or []
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
        abort(400, "ids must be a list of integers")
    return ids


@app.post("/api/features/<int:fid>/status")
def api_status(fid: int):
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in db.STATUSES:
        abort(400, "bad status")
    conn = db.connect()
    with conn:
        skipped = db.set_status(conn, [fid], status)
    if skipped:
        return jsonify(ok=False, error="This feature is queued for the newsletter. "
                                       "Remove it from the newsletter before dismissing it."), 409
    return jsonify(ok=True)


@app.post("/api/features/bulk")
def api_bulk():
    data = request.get_json(silent=True) or {}
    status = data.get("status")
    if status not in db.STATUSES:
        abort(400, "bad status")
    ids = _ids(data)
    conn = db.connect()
    with conn:
        skipped = db.set_status(conn, ids, status)
    return jsonify(ok=True, updated=len(ids) - len(skipped), skipped=skipped)


@app.post("/api/features/<int:fid>/notes")
def api_notes(fid: int):
    notes = str((request.get_json(silent=True) or {}).get("notes", ""))[:5000]
    conn = db.connect()
    with conn:
        db.set_notes(conn, fid, notes)
    return jsonify(ok=True)


@app.post("/api/rules/hide-area")
def api_hide_area():
    data = request.get_json(silent=True) or {}
    area = str(data.get("area", "")).strip()
    if not area:
        abort(400, "area required")
    conn = db.connect()
    with conn:
        n = db.remove_hidden_area(conn, area) if data.get("remove") else db.add_hidden_area(conn, area)
    return jsonify(ok=True, updated=n)


@app.post("/api/features/newsletter")
def api_newsletter_queue():
    data = request.get_json(silent=True) or {}
    ids = _ids(data)
    conn = db.connect()
    with conn:
        db.set_newsletter(conn, ids, bool(data.get("queued")))
    return jsonify(ok=True, updated=len(ids))


# ------------------------------------------------------------------ newsletter
def _issue_json(r) -> dict:
    d = dict(r)
    d["feature_ids"] = json.loads(d.pop("feature_ids_json") or "[]")
    return d


def _queue_json(r) -> dict:
    return {"id": r["id"], "name": r["name"], "area": r["area"], "audience": r["audience"],
            "release_date": r["release_date"], "post_title": r["post_title"],
            "summary": r["ai_summary"] or r["summary_raw"], "notes": r["notes"],
            "link": newsletter.feature_link(r)}


@app.get("/newsletter")
def newsletter_page():
    return render_template("newsletter.html")


@app.get("/api/newsletter")
def api_newsletter():
    conn = db.connect()
    try:
        draft = db.get_draft(conn)
        return jsonify({
            "queue": [_queue_json(r) for r in db.newsletter_queue(conn)],
            "draft": _issue_json(draft) if draft else None,
            "issues": [_issue_json(r) for r in db.list_issues(conn) if r["status"] == "sent"],
            "model": config.OPENAI_MODEL,
        })
    finally:
        conn.close()


@app.post("/api/newsletter/generate")
def api_newsletter_generate():
    conn = db.connect()
    try:
        queue = db.newsletter_queue(conn)
        try:
            d = newsletter.draft(queue)
        except newsletter.NewsletterError as e:
            return jsonify(ok=False, error=str(e)), 400
        with conn:
            issue_id = db.save_draft(conn, subject=d["subject"], preheader=d["preheader"],
                                     html=d["html"], text=d["text"], model=d["model"],
                                     feature_ids=[r["id"] for r in queue])
        return jsonify(ok=True, draft=_issue_json(db.get_issue(conn, issue_id)))
    finally:
        conn.close()


@app.post("/api/newsletter/draft")
def api_newsletter_save():
    data = request.get_json(silent=True) or {}
    html = newsletter.sanitize(str(data.get("html", ""))[:200_000])
    conn = db.connect()
    with conn:
        issue_id = db.save_draft(conn, subject=str(data.get("subject", ""))[:300],
                                 preheader=str(data.get("preheader", ""))[:500],
                                 html=html, text=newsletter.html_to_text(html))
    return jsonify(ok=True, id=issue_id, html=html)


@app.get("/api/newsletter/<int:issue_id>")
def api_newsletter_issue(issue_id: int):
    conn = db.connect()
    r = db.get_issue(conn, issue_id)
    conn.close()
    if r is None:
        abort(404)
    return jsonify(_issue_json(r))


@app.post("/api/newsletter/<int:issue_id>/sent")
def api_newsletter_sent(issue_id: int):
    conn = db.connect()
    try:
        with conn:
            n = db.mark_issue_sent(conn, issue_id)
    except ValueError as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, features=n)


@app.get("/export/interested.csv")
def export_interested():
    conn = db.connect()
    rows = [r for r in db.all_features(conn) if r["status"] == "interested"]
    conn.close()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Release date", "Post", "Area", "Feature", "Audience", "Impact",
                "Feature option", "Summary", "Notes", "Link"])
    for r in rows:
        w.writerow([r["release_date"], r["post_title"], r["area"], r["name"], r["audience"],
                    r["impact"], r["feature_option"], r["ai_summary"] or r["summary_raw"],
                    r["notes"], r["post_url"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=canvas-interested-features.csv"})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=config.DASHBOARD_PORT, debug=False)
