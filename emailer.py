"""Build and send the digest email via SendGrid."""
from __future__ import annotations

import logging
from collections import OrderedDict

from jinja2 import Environment, FileSystemLoader, select_autoescape

import config

log = logging.getLogger(__name__)
TYPE_LABELS = {"release": "Release notes", "deploy": "Deploy notes",
               "portfolio": "Portfolio release notes", "other": "Other update"}
IMPACT_ORDER = {"high": 0, "medium": 1, "low": 2, "": 3, None: 3}

_env = Environment(
    loader=FileSystemLoader(config.BASE_DIR / "templates"),
    autoescape=select_autoescape(["html"]),
)


def build_context(rows) -> dict:
    """rows: sqlite rows from db.unemailed_features()."""
    posts: "OrderedDict[int, dict]" = OrderedDict()
    counts = {"high": 0, "interested": 0, "hidden": 0}
    for r in rows:
        f = dict(r)
        p = posts.setdefault(f["post_id"], {
            "title": f["post_title"], "url": f["post_url"], "release_date": f["release_date"],
            "type_label": TYPE_LABELS.get(f["post_type"], "Update"), "digest": f["digest"],
            "availability": f["availability"], "visible": [], "hidden": [],
        })
        if f["status"] == "hidden":
            p["hidden"].append(f)
            counts["hidden"] += 1
        else:
            p["visible"].append(f)
            counts["high"] += f["impact"] == "high"
            counts["interested"] += f["status"] == "interested"

    for p in posts.values():
        areas: "OrderedDict[str, list]" = OrderedDict()
        for f in sorted(p["visible"], key=lambda f: (f["status"] != "interested",
                                                     IMPACT_ORDER.get(f["impact"], 3))):
            areas.setdefault(f["area"], []).append(f)
        p["areas"] = list(areas.items())

    return {
        "posts": list(posts.values()),
        "total_new": sum(len(p["visible"]) + len(p["hidden"]) for p in posts.values()),
        "counts": counts,
        "dashboard_url": config.DASHBOARD_URL,
        "project_dir": str(config.BASE_DIR),
    }


def render(rows) -> tuple[str, str]:
    ctx = build_context(rows)
    n = len(ctx["posts"])
    subject = f"Canvas Release Notes: {ctx['total_new']} new features in {n} post{'s' if n != 1 else ''}"
    if ctx["counts"]["high"]:
        subject += f" ({ctx['counts']['high']} high impact)"
    return subject, _env.get_template("email.html").render(**ctx)


def send(subject: str, html: str) -> bool:
    if not (config.SENDGRID_API_KEY and config.EMAIL_FROM and config.EMAIL_TO):
        log.error("SendGrid not configured (SENDGRID_API_KEY / EMAIL_FROM / EMAIL_TO); email not sent")
        return False
    from sendgrid import SendGridAPIClient
    from sendgrid.helpers.mail import Mail

    msg = Mail(from_email=config.EMAIL_FROM, to_emails=config.EMAIL_TO,
               subject=subject, html_content=html)
    try:
        resp = SendGridAPIClient(config.SENDGRID_API_KEY).send(msg)
        log.info("Email sent to %s (status %s)", ", ".join(config.EMAIL_TO), resp.status_code)
        return 200 <= resp.status_code < 300
    except Exception as e:  # noqa: BLE001
        log.error("SendGrid send failed: %s", e)
        return False
