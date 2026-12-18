"""Parse an Instructure release-note post body (HTML) into feature dicts.

Structure of a typical post:
    <h2> section (New Features / Updated Features / Other Updates / Change Log)
      <h3> feature area (Assignments, New Quizzes, ...)
        <h4> feature name, often with an audience suffix ("... - Admin, Instructor")
        <table> metadata (Permissions, Affects User Interface, Affected Areas, ...)
        <p><strong>Summary</strong></p> ... <p><strong>Change Benefit</strong></p> ...

Posts without <h4> features (e.g. code-pause change logs) fall back to one
feature per <h2> section.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date

from bs4 import BeautifulSoup, NavigableString, Tag

SKIP_SECTIONS = {"change log", "changelog"}
ROLE_WORDS = {
    "all users", "admin", "admins", "instructor", "instructors", "ta", "tas",
    "student", "students", "observer", "observers", "designer", "designers",
    "teacher", "teachers", "account admin", "account admins", "users",
    "course designers", "course designer", "parents", "parent",
}
ALLOWED_TAGS = {"p", "ul", "ol", "li", "strong", "b", "em", "i", "a", "br", "code", "h5", "h6"}
METADATA_ALIASES = {
    "permissions": "permissions",
    "affects user interface": "affects_ui",
    "affected areas": "affected_areas",
    "affected canvas areas": "affected_areas",
    "feature option name to enable": "feature_option",
    "feature availability": "availability",
}


# ---------------------------------------------------------------- helpers
def _text(el) -> str:
    if el is None:
        return ""
    if isinstance(el, NavigableString):
        return str(el).strip()
    for br in el.find_all("br"):
        br.replace_with("\n")
    txt = el.get_text(" ", strip=False)
    txt = re.sub(r"[ \t\xa0]+", " ", txt)
    txt = re.sub(r" *\n *", "\n", txt)
    return txt.strip()


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:120]


def split_notice(title: str) -> tuple[str, str]:
    """'Foo- Admin [Delayed as of 2026-11-20]' -> ('Foo- Admin', 'Delayed as of 2026-11-20')."""
    m = re.match(r"^(.*?)\s*\[([^\]]+)\]\s*$", title)
    return (m.group(1), m.group(2).strip()) if m else (title, "")


def split_audience(title: str) -> tuple[str, str]:
    """'Turnitin EULA Enforcement- Instructor, Student' -> (name, 'Instructor, Student')."""
    m = re.match(r"^(.*\S)\s*[-–—]\s*([^-–—]+)$", title)
    if m:
        roles = [r.strip() for r in m.group(2).split(",") if r.strip()]
        if roles and all(r.lower() in ROLE_WORDS for r in roles):
            return m.group(1).strip(), ", ".join(roles)
    return title.strip(), ""


def clean_html(nodes) -> str:
    """Return a small, safe HTML fragment (whitelisted tags, http links only)."""
    soup = BeautifulSoup("", "html.parser")
    wrapper = soup.new_tag("div")
    for n in nodes:
        if isinstance(n, NavigableString):
            if str(n).strip():
                p = soup.new_tag("p")
                p.string = str(n).strip()
                wrapper.append(p)
            continue
        if not isinstance(n, Tag) or n.name == "table":
            continue
        frag = BeautifulSoup(str(n), "html.parser")
        for bad in frag.select(".embedExternal, table, script, style, svg, img, iframe"):
            bad.decompose()
        for tag in frag.find_all(True):
            if tag.name not in ALLOWED_TAGS:
                tag.unwrap()
                continue
            href = tag.get("href") if tag.name == "a" else None
            tag.attrs = {}
            if href and re.match(r"^https?://", href):
                tag.attrs = {"href": href, "target": "_blank", "rel": "noopener"}
        # drop empty paragraphs
        for p in frag.find_all(["p", "strong"]):
            if not p.get_text(strip=True) and not p.find("br"):
                p.decompose()
        wrapper.append(frag)
    html = "".join(str(c) for c in wrapper.contents)
    return re.sub(r"(<br/>\s*){2,}", "<br/>", html).strip()


def parse_table(table: Tag) -> dict:
    meta = {}
    for tr in table.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        label = _text(cells[0]).rstrip(":").strip()
        values = [_text(p) for p in cells[1].find_all("p")] or [_text(cells[1])]
        value = "; ".join(v for v in values if v)
        if label:
            meta[label] = value
    return meta


def _labeled_block(nodes, label: str) -> str:
    """Text following a <p><strong>Label</strong></p> up to the next bold label."""
    out, capturing = [], False
    for n in nodes:
        if not isinstance(n, Tag):
            continue
        t = _text(n)
        is_label = n.name == "p" and n.find("strong") and _text(n.find("strong")) == t and t
        if is_label:
            if capturing:
                break
            if t.rstrip(":").strip().lower() == label.lower():
                capturing = True
            continue
        if capturing and t:
            out.append(t)
        # inline "Summary: text" form
        if not capturing and n.name == "p":
            m = re.match(rf"^{label}\s*:\s*(.+)$", t, re.I | re.S)
            if m:
                return m.group(1).strip()
    return "\n".join(out).strip()


def _make_feature(post_id, section, area, title, anchor, nodes) -> dict:
    title_core, notice = split_notice(title)
    name, audience = split_audience(title_core)
    meta = {}
    for n in nodes:
        if isinstance(n, Tag):
            table = n if n.name == "table" else n.find("table")
            if table is not None and not meta:
                meta = parse_table(table)
    norm = {}
    for k, v in meta.items():
        key = METADATA_ALIASES.get(k.lower())
        if key:
            norm[key] = v
    if not audience:
        for n in nodes:
            m = re.match(r"^Affected Users\s*:\s*(.+)$", _text(n) if isinstance(n, Tag) else "", re.I)
            if m:
                audience = m.group(1).strip()
                break

    summary = _labeled_block(nodes, "Summary")
    full_text = "\n".join(
        _text(n) for n in nodes
        if isinstance(n, Tag) and n.name != "table" and not n.find("table")
        and not n.select_one(".embedExternal")
        and "embedExternal" not in (n.get("class") or [])
    ).strip()
    full_text = re.sub(r"\n{2,}", "\n", full_text)
    if not summary:
        summary = full_text[:600]

    anchor = anchor or _slug(f"{section}-{title}")
    details_html = clean_html(nodes)
    content_hash = hashlib.sha1(
        json.dumps([section, area, title, meta, full_text], sort_keys=True).encode()
    ).hexdigest()
    return {
        "feature_key": f"{post_id}:{anchor}",
        "anchor": anchor,
        "section": section,
        "area": area or "General",
        "name": name,
        "audience": audience,
        "notice": notice,
        "permissions": norm.get("permissions", ""),
        "affects_ui": norm.get("affects_ui", ""),
        "affected_areas": norm.get("affected_areas", ""),
        "feature_option": norm.get("feature_option", ""),
        "metadata": meta,
        "summary_raw": summary,
        "full_text": full_text,
        "details_html": details_html,
        "content_hash": content_hash,
    }


# ---------------------------------------------------------------- main
def parse_features(body_html: str, post_id: int | str = 0) -> list[dict]:
    soup = BeautifulSoup(body_html or "", "html.parser")
    root = soup
    # Flatten: top-level children of the body
    elements = [e for e in root.contents if isinstance(e, Tag) or str(e).strip()]

    features: list[dict] = []
    section = area = ""
    current = None  # dict(title, anchor, nodes, section, area)
    section_nodes: list = []
    section_anchor = ""
    section_has_h4 = False
    seen_keys: set[str] = set()

    def flush_feature():
        nonlocal current
        if current:
            f = _make_feature(post_id, current["section"], current["area"],
                              current["title"], current["anchor"], current["nodes"])
            if f["feature_key"] in seen_keys:
                f["feature_key"] += f"-{len(features)}"
            seen_keys.add(f["feature_key"])
            features.append(f)
        current = None

    def flush_section():
        """Sections with no <h4> (e.g. code-pause logs) become one feature."""
        nonlocal section_nodes
        if section and not section_has_h4 and section.lower() not in SKIP_SECTIONS:
            nodes = [n for n in section_nodes if isinstance(n, Tag) and _text(n)]
            if nodes:
                title = section
                # Prefer a standalone bold paragraph that isn't a "Label:" line
                for n in nodes:
                    if isinstance(n, Tag) and n.name == "p" and n.find("strong"):
                        t = _text(n)
                        if t and ":" not in t and _text(n.find("strong")) == t:
                            title = f"{t.rstrip('.')} ({section})" if re.match(r"^\d{4}-\d{2}-\d{2}$", section) else t.rstrip(".")
                            break
                f = _make_feature(post_id, section, area or "", title, section_anchor, nodes)
                if f["feature_key"] not in seen_keys:
                    seen_keys.add(f["feature_key"])
                    features.append(f)
        section_nodes = []

    for el in elements:
        name = el.name if isinstance(el, Tag) else None
        if name == "h2":
            flush_feature()
            flush_section()
            section = _text(el)
            section_anchor = el.get("data-id") or _slug(section)
            section_has_h4 = False
            area = ""
            continue
        if not section or section.lower() in SKIP_SECTIONS:
            continue  # intro text before the first <h2>, or change log
        if name == "h3":
            flush_feature()
            area = _text(el)
            continue
        if name == "h4":
            flush_feature()
            section_has_h4 = True
            title = _text(el)
            current = {"title": title, "anchor": el.get("data-id") or _slug(title),
                       "nodes": [], "section": section, "area": area}
            continue
        if current is not None:
            current["nodes"].append(el)
        else:
            section_nodes.append(el)

    flush_feature()
    flush_section()
    return features


# ---------------------------------------------------------------- post-level
def classify_post(title: str) -> str:
    t = title.lower()
    if "deploy notes" in t:
        return "deploy"
    if "portfolio" in t:
        return "portfolio"
    if "release notes" in t:
        return "release"
    return "other"


def release_date_from_title(title: str, fallback: str = "") -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", title)
    if m:
        try:
            date.fromisoformat(m.group(1))
            return m.group(1)
        except ValueError:
            pass
    return (fallback or "")[:10]


def availability_note(body_html: str) -> str:
    soup = BeautifulSoup(body_html or "", "html.parser")
    c = soup.select_one(".callout")
    return _text(c) if c else ""
