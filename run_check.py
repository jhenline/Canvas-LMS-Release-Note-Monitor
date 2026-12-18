#!/usr/bin/env python3
"""Check Instructure for new/updated Canvas release notes, summarize, store, and email.

Examples:
    python run_check.py                      # normal weekly run
    python run_check.py --backfill 90        # first run: load the last 90 days
    python run_check.py --dry-run            # fetch + parse only, print, no DB/email
    python run_check.py --no-email           # update DB/dashboard, don't email
    python run_check.py --preview out.html   # write the email to a file instead of sending
    python run_check.py --mark-sent          # mark everything as emailed without sending
"""
from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler

import config
import db
import emailer
import fetcher
import parser as notes_parser
import summarizer

log = logging.getLogger("run_check")


def setup_logging() -> None:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(config.LOG_DIR / "run.log", maxBytes=1_000_000, backupCount=3)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.handlers = [fh, sh]
    logging.getLogger("httpx").setLevel(logging.WARNING)


def to_post_record(p: dict) -> dict:
    title = p["name"]
    return {
        "id": p["discussionID"],
        "title": title,
        "post_type": notes_parser.classify_post(title),
        "release_date": notes_parser.release_date_from_title(title, p.get("dateInserted", "")),
        "url": p.get("canonicalUrl") or p.get("url"),
        "date_inserted": p.get("dateInserted"),
        "date_updated": p.get("dateUpdated") or p.get("dateInserted"),
        "availability": notes_parser.availability_note(p.get("body", "")),
        "body_html": p.get("body", ""),
    }


def process(conn, api_posts: list[dict], resummarize: bool = False) -> int:
    """Store new/updated posts and summarize changed features. Returns # posts processed."""
    processed = 0
    for p in reversed(api_posts):  # oldest first, so status inheritance flows forward
        rec = to_post_record(p)
        existing = db.get_post(conn, rec["id"])
        if existing and existing["date_updated"] == rec["date_updated"] and not resummarize:
            continue
        if "body" not in p:
            p = fetcher.get_post(rec["id"])
            rec = to_post_record(p)

        features = notes_parser.parse_features(rec["body_html"], rec["id"])
        db.upsert_post(conn, rec)
        changes = db.upsert_features(conn, rec["id"], features)
        log.info("%s %r: %d features (%d new, %d changed)",
                 "Updated" if existing else "New", rec["title"], len(features),
                 len(changes["new"]), len(changes["changed"]))

        if changes["new"] or changes["changed"] or resummarize or not (existing and existing["digest"]):
            result = summarizer.summarize_post(rec["title"], rec["availability"], features)
            for item in result["features"]:
                db.set_ai_fields(conn, item["key"], item["summary"], item["impact"], item["tags"])
            if result["digest"] or not existing:
                db.set_digest(conn, rec["id"], result["digest"])
        conn.commit()
        processed += 1
    return processed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backfill", type=int, metavar="DAYS",
                    help="load posts from the last DAYS days (default on first run: %d)" % config.DEFAULT_BACKFILL_DAYS)
    ap.add_argument("--dry-run", action="store_true", help="fetch and parse only; print results")
    ap.add_argument("--no-email", action="store_true", help="update the database but do not email")
    ap.add_argument("--preview", metavar="FILE", help="write the email HTML to FILE instead of sending")
    ap.add_argument("--mark-sent", action="store_true", help="mark all pending features as emailed")
    ap.add_argument("--resummarize", action="store_true", help="re-run AI summaries for fetched posts")
    args = ap.parse_args(argv)
    setup_logging()

    conn = db.connect()
    first_run = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 0
    days = args.backfill or (config.DEFAULT_BACKFILL_DAYS if first_run else config.RECENT_WINDOW_DAYS)

    try:
        api_posts = fetcher.list_posts(since_days=days)
    except Exception as e:  # noqa: BLE001
        log.error("Could not fetch posts from Instructure: %s", e)
        return 1
    log.info("Fetched %d posts from category %s%s", len(api_posts), config.CATEGORY_ID,
             f" (last {days} days)" if days else "")

    if args.dry_run:
        for p in api_posts:
            feats = notes_parser.parse_features(p.get("body", ""), p["discussionID"])
            print(f"\n== {p['name']}  [{notes_parser.classify_post(p['name'])}]  {len(feats)} features")
            for f in feats:
                print(f"   - [{f['area']}] {f['name']}" + (f"  ({f['audience']})" if f["audience"] else ""))
        return 0

    n = process(conn, api_posts, resummarize=args.resummarize)
    log.info("Processed %d new/updated posts", n)

    pending = db.unemailed_features(conn)
    if args.mark_sent:
        db.mark_emailed(conn, [r["id"] for r in pending])
        conn.commit()
        log.info("Marked %d features as emailed", len(pending))
        return 0
    if not pending:
        log.info("Nothing new to email")
        return 0

    subject, html = emailer.render(pending)
    if args.preview:
        with open(args.preview, "w", encoding="utf-8") as fh:
            fh.write(html)
        log.info("Email preview written to %s (subject: %s)", args.preview, subject)
        return 0
    if args.no_email:
        log.info("%d features pending email (--no-email)", len(pending))
        return 0
    if emailer.send(subject, html):
        db.mark_emailed(conn, [r["id"] for r in pending])
        conn.commit()
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
