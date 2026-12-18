"""SQLite storage for posts, features, and show/hide preferences."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id              INTEGER PRIMARY KEY,          -- Instructure discussionID
    title           TEXT NOT NULL,
    post_type       TEXT NOT NULL,                -- release | deploy | portfolio | other
    release_date    TEXT,                         -- YYYY-MM-DD (production date from title)
    url             TEXT,
    date_inserted   TEXT,
    date_updated    TEXT,
    availability    TEXT,                         -- callout text (beta/prod dates)
    body_html       TEXT,
    digest          TEXT,
    fetched_at      TEXT
);

CREATE TABLE IF NOT EXISTS features (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id         INTEGER NOT NULL REFERENCES posts(id),
    feature_key     TEXT NOT NULL UNIQUE,
    anchor          TEXT,
    section         TEXT,
    area            TEXT,
    name            TEXT,
    audience        TEXT,
    notice          TEXT DEFAULT '',              -- e.g. "Delayed as of 2026-11-20"
    permissions     TEXT,
    affects_ui      TEXT,
    affected_areas  TEXT,
    feature_option  TEXT,
    metadata_json   TEXT,
    summary_raw     TEXT,
    details_html    TEXT,
    content_hash    TEXT,
    ai_summary      TEXT,
    impact          TEXT,                         -- low | medium | high
    tags_json       TEXT DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'new',  -- new | interested | hidden
    notes           TEXT DEFAULT '',
    removed         INTEGER NOT NULL DEFAULT 0,   -- no longer present in the post
    first_seen      TEXT,
    emailed_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_features_post ON features(post_id);
CREATE INDEX IF NOT EXISTS idx_features_status ON features(status);

CREATE TABLE IF NOT EXISTS newsletter_issues (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    status           TEXT NOT NULL DEFAULT 'draft',  -- draft | sent (at most one draft)
    created_at       TEXT,
    updated_at       TEXT,
    sent_at          TEXT,
    subject          TEXT DEFAULT '',
    preheader        TEXT DEFAULT '',
    html             TEXT DEFAULT '',
    text             TEXT DEFAULT '',
    model            TEXT DEFAULT '',
    feature_ids_json TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS hidden_areas (
    area            TEXT PRIMARY KEY,
    created_at      TEXT
);
"""

STATUSES = ("new", "interested", "hidden")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


# Columns added after the first release; ALTER TABLE upgrades existing databases in place.
_ADDED_COLUMNS = {
    "features": {
        "newsletter": "TEXT NOT NULL DEFAULT ''",   # '' | queued | sent
        "newsletter_issue_id": "INTEGER",
    },
}


def _migrate(conn) -> None:
    for table, cols in _ADDED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, ddl in cols.items():
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    conn.commit()


# ------------------------------------------------------------------ posts
def get_post(conn, post_id: int):
    return conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()


def upsert_post(conn, p: dict) -> None:
    conn.execute(
        """
        INSERT INTO posts (id, title, post_type, release_date, url, date_inserted,
                           date_updated, availability, body_html, fetched_at)
        VALUES (:id, :title, :post_type, :release_date, :url, :date_inserted,
                :date_updated, :availability, :body_html, :fetched_at)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title, post_type = excluded.post_type,
            release_date = excluded.release_date, url = excluded.url,
            date_updated = excluded.date_updated, availability = excluded.availability,
            body_html = excluded.body_html, fetched_at = excluded.fetched_at
        """,
        {**p, "fetched_at": now()},
    )


def set_digest(conn, post_id: int, digest: str) -> None:
    conn.execute("UPDATE posts SET digest = ? WHERE id = ?", (digest, post_id))


# ------------------------------------------------------------------ features
def _inherited_status(conn, area: str, name: str) -> str:
    """New features inherit a prior decision for the same area+name, or an area rule."""
    if conn.execute("SELECT 1 FROM hidden_areas WHERE area = ?", (area,)).fetchone():
        return "hidden"
    row = conn.execute(
        """SELECT status FROM features
           WHERE lower(area) = lower(?) AND lower(name) = lower(?) AND status != 'new'
           ORDER BY id DESC LIMIT 1""",
        (area, name),
    ).fetchone()
    return row["status"] if row else "new"


def upsert_features(conn, post_id: int, features: list[dict]) -> dict:
    """Insert/update parsed features. Never overwrites status or notes.

    Returns {"new": [feature_key...], "changed": [...], "unchanged": [...]}.
    """
    result = {"new": [], "changed": [], "unchanged": []}
    keys = []
    for f in features:
        keys.append(f["feature_key"])
        row = conn.execute(
            "SELECT id, content_hash FROM features WHERE feature_key = ?", (f["feature_key"],)
        ).fetchone()
        values = {
            "post_id": post_id,
            "feature_key": f["feature_key"],
            "anchor": f["anchor"],
            "section": f["section"],
            "area": f["area"],
            "name": f["name"],
            "audience": f["audience"],
            "notice": f.get("notice", ""),
            "permissions": f["permissions"],
            "affects_ui": f["affects_ui"],
            "affected_areas": f["affected_areas"],
            "feature_option": f["feature_option"],
            "metadata_json": json.dumps(f["metadata"]),
            "summary_raw": f["summary_raw"],
            "details_html": f["details_html"],
            "content_hash": f["content_hash"],
        }
        if row is None:
            values["status"] = _inherited_status(conn, f["area"], f["name"])
            values["first_seen"] = now()
            cols = ", ".join(values)
            conn.execute(
                f"INSERT INTO features ({cols}) VALUES ({', '.join(':' + c for c in values)})",
                values,
            )
            result["new"].append(f["feature_key"])
        else:
            sets = ", ".join(f"{c} = :{c}" for c in values if c != "feature_key")
            conn.execute(
                f"UPDATE features SET {sets}, removed = 0 WHERE feature_key = :feature_key", values
            )
            bucket = "unchanged" if row["content_hash"] == f["content_hash"] else "changed"
            result[bucket].append(f["feature_key"])

    # Mark features that disappeared from the post
    if keys:
        q = ",".join("?" * len(keys))
        conn.execute(
            f"UPDATE features SET removed = 1 WHERE post_id = ? AND feature_key NOT IN ({q})",
            (post_id, *keys),
        )
    return result


def set_ai_fields(conn, feature_key: str, ai_summary: str, impact: str, tags: list[str]) -> None:
    conn.execute(
        "UPDATE features SET ai_summary = ?, impact = ?, tags_json = ? WHERE feature_key = ?",
        (ai_summary, impact, json.dumps(tags), feature_key),
    )


def features_for_post(conn, post_id: int):
    return conn.execute(
        "SELECT * FROM features WHERE post_id = ? AND removed = 0 ORDER BY id", (post_id,)
    ).fetchall()


def unemailed_features(conn):
    return conn.execute(
        """SELECT f.*, p.title AS post_title, p.url AS post_url, p.release_date,
                  p.post_type, p.digest, p.availability, p.date_inserted
           FROM features f JOIN posts p ON p.id = f.post_id
           WHERE f.emailed_at IS NULL AND f.removed = 0
           ORDER BY p.release_date DESC, p.id DESC, f.id"""
    ).fetchall()


def mark_emailed(conn, feature_ids: list[int]) -> None:
    ts = now()
    conn.executemany("UPDATE features SET emailed_at = ? WHERE id = ?", [(ts, i) for i in feature_ids])


# ------------------------------------------------------------------ dashboard
def all_features(conn):
    return conn.execute(
        """SELECT f.*, p.title AS post_title, p.url AS post_url, p.release_date,
                  p.post_type, p.date_inserted
           FROM features f JOIN posts p ON p.id = f.post_id
           WHERE f.removed = 0
           ORDER BY COALESCE(p.release_date, p.date_inserted) DESC, p.id DESC, f.id"""
    ).fetchall()


def all_posts(conn):
    return conn.execute(
        """SELECT p.id, p.title, p.post_type, p.release_date, p.url, p.digest,
                  p.availability, p.date_inserted,
                  (SELECT COUNT(*) FROM features f WHERE f.post_id = p.id AND f.removed = 0) AS n
           FROM posts p ORDER BY COALESCE(p.release_date, p.date_inserted) DESC, p.id DESC"""
    ).fetchall()


def set_status(conn, ids: list[int], status: str) -> list[int]:
    """Set status; features queued for the newsletter can't be dismissed. Returns skipped ids."""
    if status not in STATUSES:
        raise ValueError(f"bad status {status!r}")
    skipped = []
    for i in ids:
        if status == "hidden":
            cur = conn.execute("UPDATE features SET status = 'hidden' "
                               "WHERE id = ? AND newsletter != 'queued'", (i,))
            if cur.rowcount == 0 and conn.execute("SELECT 1 FROM features WHERE id = ?", (i,)).fetchone():
                skipped.append(i)
        else:
            conn.execute("UPDATE features SET status = ? WHERE id = ?", (status, i))
    return skipped


def set_notes(conn, feature_id: int, notes: str) -> None:
    conn.execute("UPDATE features SET notes = ? WHERE id = ?", (notes, feature_id))


def hidden_areas(conn) -> list[str]:
    return [r["area"] for r in conn.execute("SELECT area FROM hidden_areas ORDER BY area")]


def add_hidden_area(conn, area: str) -> int:
    conn.execute(
        "INSERT OR IGNORE INTO hidden_areas (area, created_at) VALUES (?, ?)", (area, now())
    )
    cur = conn.execute(
        "UPDATE features SET status = 'hidden' WHERE area = ? AND status = 'new' "
        "AND newsletter != 'queued'", (area,)
    )
    return cur.rowcount


def remove_hidden_area(conn, area: str) -> int:
    conn.execute("DELETE FROM hidden_areas WHERE area = ?", (area,))
    cur = conn.execute(
        "UPDATE features SET status = 'new' WHERE area = ? AND status = 'hidden'", (area,)
    )
    return cur.rowcount


# ------------------------------------------------------------------ newsletter
def set_newsletter(conn, ids: list[int], queued: bool) -> None:
    """Queue or unqueue features. Unqueueing only affects queued features; sent ones stay sent."""
    if queued:
        # Re-queueing an already-sent feature is allowed (e.g. a follow-up mention).
        conn.executemany(
            "UPDATE features SET newsletter = 'queued', newsletter_issue_id = NULL WHERE id = ?",
            [(i,) for i in ids])
        # A queued feature can't stay dismissed: bring it back to "new".
        conn.executemany("UPDATE features SET status = 'new' WHERE id = ? AND status = 'hidden'",
                         [(i,) for i in ids])
    else:
        conn.executemany(
            "UPDATE features SET newsletter = '' WHERE id = ? AND newsletter = 'queued'",
            [(i,) for i in ids])


def newsletter_queue(conn):
    return conn.execute(
        """SELECT f.*, p.title AS post_title, p.url AS post_url, p.release_date,
                  p.post_type, p.availability
           FROM features f JOIN posts p ON p.id = f.post_id
           WHERE f.newsletter = 'queued' AND f.removed = 0
           ORDER BY COALESCE(p.release_date, p.date_inserted), f.area, f.id"""
    ).fetchall()


def get_draft(conn):
    return conn.execute(
        "SELECT * FROM newsletter_issues WHERE status = 'draft' ORDER BY id DESC LIMIT 1"
    ).fetchone()


def get_issue(conn, issue_id: int):
    return conn.execute("SELECT * FROM newsletter_issues WHERE id = ?", (issue_id,)).fetchone()


def save_draft(conn, *, subject: str, preheader: str, html: str, text: str,
               model: str | None = None, feature_ids: list[int] | None = None) -> int:
    """Create or update the single draft issue. Returns its id."""
    draft = get_draft(conn)
    ts = now()
    if draft is None:
        cur = conn.execute(
            """INSERT INTO newsletter_issues (status, created_at, updated_at, subject, preheader,
                                              html, text, model, feature_ids_json)
               VALUES ('draft', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, ts, subject, preheader, html, text, model or "", json.dumps(feature_ids or [])))
        return cur.lastrowid
    sets = {"updated_at": ts, "subject": subject, "preheader": preheader, "html": html, "text": text}
    if model is not None:
        sets["model"] = model
    if feature_ids is not None:
        sets["feature_ids_json"] = json.dumps(feature_ids)
    conn.execute(
        f"UPDATE newsletter_issues SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
        (*sets.values(), draft["id"]))
    return draft["id"]


def mark_issue_sent(conn, issue_id: int) -> int:
    """Mark the draft as sent and move its features (still queued) to 'sent'. Returns # features."""
    issue = get_issue(conn, issue_id)
    if issue is None or issue["status"] != "draft":
        raise ValueError("not a draft issue")
    ids = json.loads(issue["feature_ids_json"] or "[]")
    if not ids:  # draft written by hand without generating: file whatever is queued now
        ids = [r["id"] for r in newsletter_queue(conn)]
        conn.execute("UPDATE newsletter_issues SET feature_ids_json = ? WHERE id = ?",
                     (json.dumps(ids), issue_id))
    conn.execute("UPDATE newsletter_issues SET status = 'sent', sent_at = ?, updated_at = ? "
                 "WHERE id = ?", (now(), now(), issue_id))
    conn.executemany(
        "UPDATE features SET newsletter = 'sent', newsletter_issue_id = ? "
        "WHERE id = ? AND newsletter = 'queued'", [(issue_id, i) for i in ids])
    return len(ids)


def list_issues(conn):
    return conn.execute(
        "SELECT id, status, created_at, updated_at, sent_at, subject, feature_ids_json "
        "FROM newsletter_issues ORDER BY id DESC"
    ).fetchall()
