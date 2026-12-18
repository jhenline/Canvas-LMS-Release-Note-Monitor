"""Draft a user-facing newsletter from features queued in the dashboard.

The model returns structured JSON (titles, short bodies, link text); we render the
HTML ourselves so links always point at Instructure's release notes and the markup
is simple enough to paste cleanly into an email campaign editor.
"""
from __future__ import annotations

import json
import logging
import re

from bs4 import BeautifulSoup, NavigableString, Tag
from jinja2 import Environment, FileSystemLoader, select_autoescape

import config
import summarizer

log = logging.getLogger(__name__)

_env = Environment(loader=FileSystemLoader(config.BASE_DIR / "templates"),
                   autoescape=select_autoescape(["html"]))

INSTRUCTIONS = """You write the Canvas LMS updates newsletter for {audience}.
It is emailed to the campus community and posted on the campus "Canvas Updates" web page.

House style:
- Friendly, clear, and brief. Address faculty as "you"; when students are affected or will notice
  something, say so plainly (e.g. "Students will see ...").
- Each item: a short Title Case title (2-6 words, no trailing punctuation) and a body of 1-3 short
  sentences (about 40-80 words) explaining what changes and why it helps. Say whether it is
  available now, turned on automatically, or needs a Feature Option or an admin to enable it, when
  the source says so. Mention dates only if the source gives them.
- Avoid jargon and internal codes; expand acronyms the first time. No marketing hype, no emoji.
- Do not invent details that are not in the source. If the staff notes give local context
  (e.g. "enabled for Fall"), use it.
- link_text: a short phrase for the "learn more" link, e.g. "Read more about Practice Quizzes".
  Never write URLs; links are added automatically.
- subject: under 60 characters. preheader: one sentence under 100 characters.
- intro: 1-2 sentences introducing this round of updates. closing: one short sentence inviting
  questions or pointing to support (do not invent an email address or phone number).
Return items in the same order and with the same keys you were given."""


def _schema(keys: list[str]) -> dict:
    return {
        "type": "object", "additionalProperties": False,
        "required": ["subject", "preheader", "intro", "items", "closing"],
        "properties": {
            "subject": {"type": "string"},
            "preheader": {"type": "string"},
            "intro": {"type": "string"},
            "closing": {"type": "string"},
            "items": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["key", "title", "body", "link_text"],
                "properties": {
                    "key": {"type": "string", "enum": keys},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "link_text": {"type": "string"},
                },
            }},
        },
    }


def feature_link(f) -> str:
    url = f["post_url"] or ""
    return f"{url}#{f['anchor']}" if url and f["anchor"] else url


def _payload(features) -> list[dict]:
    out = []
    for f in features:
        out.append({
            "key": str(f["id"]),
            "title": f["name"],
            "area": f["area"],
            "audience": f["audience"],
            "release": f"{f['post_title']} (production {f['release_date']})" if f["release_date"] else f["post_title"],
            "availability": f["availability"] or "",
            "notice": f["notice"] or "",
            "feature_option": f["feature_option"] or "",
            "summary": f["ai_summary"] or "",
            "source_text": (f["summary_raw"] or "")[:1500],
            "staff_notes": f["notes"] or "",
        })
    return out


class NewsletterError(RuntimeError):
    pass


def draft(features) -> dict:
    """Return {subject, preheader, html, text, model} for the given queued feature rows."""
    if not features:
        raise NewsletterError("No features are queued for the newsletter.")
    if not config.OPENAI_API_KEY:
        raise NewsletterError("OPENAI_API_KEY is not set in .env.")
    try:
        data = summarizer.openai_json(
            "newsletter_draft",
            INSTRUCTIONS.format(audience=config.NEWSLETTER_AUDIENCE),
            "Features to include (JSON):\n" + json.dumps(_payload(features), ensure_ascii=False, indent=1),
            _schema([str(f["id"]) for f in features]),
        )
    except Exception as e:  # noqa: BLE001
        log.error("Newsletter draft failed: %s", e)
        raise NewsletterError(
            f"OpenAI request failed ({e}). Check OPENAI_API_KEY and OPENAI_MODEL "
            f"(currently {config.OPENAI_MODEL!r}) in .env.") from e
    html, text = render(data, features)
    return {"subject": data["subject"].strip(), "preheader": data["preheader"].strip(),
            "html": html, "text": text, "model": config.OPENAI_MODEL}


def render(data: dict, features) -> tuple[str, str]:
    by_id = {str(f["id"]): f for f in features}
    items = []
    for it in data.get("items", []):
        f = by_id.get(it["key"])
        if f is None:
            continue
        items.append({"title": it["title"].strip(), "body": it["body"].strip(),
                      "link_text": it["link_text"].strip() or "Read more", "url": feature_link(f)})
    # Any feature the model skipped still appears, using our own summary.
    seen = {it["key"] for it in data.get("items", [])}
    for k, f in by_id.items():
        if k not in seen:
            items.append({"title": f["name"], "body": f["ai_summary"] or f["summary_raw"] or "",
                          "link_text": f"Read more about {f['name']}", "url": feature_link(f)})
    ctx = {"intro": data.get("intro", "").strip(), "items": items,
           "closing": data.get("closing", "").strip(), "signoff": config.NEWSLETTER_FROM}
    html = _env.get_template("newsletter_fragment.html").render(**ctx).strip()
    html = re.sub(r"\n\s*\n+", "\n", html)
    return html, html_to_text(html)


# ------------------------------------------------------------------ edited HTML
ALLOWED = {"p", "h2", "h3", "h4", "ul", "ol", "li", "strong", "b", "em", "i", "u", "a", "br"}


def sanitize(html: str) -> str:
    """Whitelist the editor's HTML: simple tags only, http(s) links only, no attributes."""
    soup = BeautifulSoup(html or "", "html.parser")
    for bad in soup.find_all(["script", "style", "iframe", "object", "embed", "img", "svg", "meta", "link"]):
        bad.decompose()
    for tag in soup.find_all(True):
        if tag.name == "div":
            tag.name = "p"  # contenteditable often creates <div> lines
        if tag.name not in ALLOWED:
            tag.unwrap()
            continue
        href = tag.get("href") if tag.name == "a" else None
        tag.attrs = {}
        if href and re.match(r"^https?://", href.strip()):
            tag.attrs = {"href": href.strip()}
    for p in soup.find_all("p"):  # unwrap <p> nested inside <p> from div conversion
        if p.find_parent("p"):
            p.unwrap()
    return str(soup).strip()


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for a in soup.find_all("a"):
        href = a.get("href")
        a.replace_with(f"{a.get_text()} ({href})" if href else a.get_text())
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert(0, NavigableString("• "))
    lines = []
    for el in soup.find_all(["h2", "h3", "h4", "p", "li"]):
        if el.find_parent(["li"]) and el.name == "p":
            continue
        t = re.sub(r"[ \t]+", " ", el.get_text()).strip()
        if not t:
            continue
        if el.name in ("h2", "h3", "h4"):
            lines += ["", t.upper() if el.name == "h2" else t]
        else:
            lines.append(t)
            if el.name == "p":
                lines.append("")
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
