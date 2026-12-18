"""Summarize a release-note post with OpenAI (Responses API + Structured Outputs).

One call per post: returns a post-level digest plus a short summary, impact
rating, and tags for each feature. If the API key is missing or the call fails,
falls back to Instructure's own Summary text so the pipeline keeps working.
"""
from __future__ import annotations

import json
import logging

import config

log = logging.getLogger(__name__)
MAX_FEATURE_CHARS = 3500
_disabled_reason = ""  # set when the model itself is unusable, to skip further calls this run

SYSTEM_PROMPT = """You summarize Instructure Canvas LMS release notes for this audience:
{org}

For each feature, write:
- summary: 1-2 plain-language sentences on what changes and who notices it.
- impact: "high" (visible change for many users, enforced/required change, removal, or action needed by admins),
  "medium" (useful change for a specific group or an optional feature to consider enabling),
  "low" (minor fix, wording change, niche report or setting).
- tags: 1-3 tags chosen only from this list: {tags}.

Then write a digest: 2-4 sentences highlighting what matters most in this post (action items,
enforced changes, removals, notable new features). Be concrete and do not use marketing language.
Return the features in the same order and with the same keys you were given."""


def _schema(keys: list[str]) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["digest", "features"],
        "properties": {
            "digest": {"type": "string"},
            "features": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["key", "summary", "impact", "tags"],
                    "properties": {
                        "key": {"type": "string", "enum": keys},
                        "summary": {"type": "string"},
                        "impact": {"type": "string", "enum": ["low", "medium", "high"]},
                        "tags": {"type": "array", "items": {"type": "string", "enum": config.TAGS}},
                    },
                },
            },
        },
    }


def openai_json(name: str, instructions: str, user_input: str, schema: dict) -> dict:
    """One Responses API call with a strict JSON schema. Raises on any failure."""
    from openai import OpenAI

    client = OpenAI(api_key=config.OPENAI_API_KEY)
    kwargs = dict(
        model=config.OPENAI_MODEL,
        instructions=instructions,
        input=user_input,
        text={"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
    )
    if config.OPENAI_MODEL.startswith(("gpt-5", "gpt-6", "o")):
        kwargs["reasoning"] = {"effort": "low"}
    resp = client.responses.create(**kwargs)
    return json.loads(resp.output_text)


def fallback(features: list[dict]) -> dict:
    """Non-AI result using Instructure's own text."""
    out = []
    for f in features:
        s = (f.get("summary_raw") or "").strip().replace("\n", " ")
        if len(s) > 400:
            s = s[:397].rsplit(" ", 1)[0] + "…"
        out.append({"key": f["feature_key"], "summary": s, "impact": "", "tags": []})
    return {"digest": "", "features": out, "ai": False}


def summarize_post(title: str, availability: str, features: list[dict]) -> dict:
    """Return {"digest": str, "features": [{key, summary, impact, tags}], "ai": bool}."""
    if not features:
        return {"digest": "", "features": [], "ai": False}
    if not config.OPENAI_API_KEY:
        log.info("OPENAI_API_KEY not set; using Instructure summaries for %r", title)
        return fallback(features)

    global _disabled_reason
    if _disabled_reason:
        return fallback(features)

    payload = []
    for f in features:
        payload.append({
            "key": f["feature_key"],
            "section": f["section"],
            "area": f["area"],
            "name": f["name"],
            "audience": f["audience"],
            "metadata": f["metadata"],
            "text": (f.get("full_text") or f.get("summary_raw") or "")[:MAX_FEATURE_CHARS],
        })
    user_msg = (
        f"Post: {title}\n{availability}\n\nFeatures (JSON):\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
    )

    try:
        data = openai_json(
            "release_summary",
            SYSTEM_PROMPT.format(org=config.ORG_CONTEXT, tags=", ".join(config.TAGS)),
            user_msg,
            _schema([f["feature_key"] for f in features]),
        )
    except Exception as e:  # noqa: BLE001 - never let summarization break the run
        msg = str(e)
        if getattr(e, "status_code", None) in (401, 403, 404) or "deprecated" in msg.lower():
            _disabled_reason = msg
            log.error("OpenAI unusable (%s). Using Instructure summaries for the rest of this run. "
                      "Check OPENAI_API_KEY / OPENAI_MODEL (currently %r) in .env, then rerun "
                      "with --resummarize.", msg, config.OPENAI_MODEL)
        else:
            log.error("OpenAI summarization failed for %r: %s", title, e)
        return fallback(features)

    by_key = {x["key"]: x for x in data.get("features", [])}
    fb = {x["key"]: x for x in fallback(features)["features"]}
    merged = [by_key.get(f["feature_key"], fb[f["feature_key"]]) for f in features]
    return {"digest": data.get("digest", ""), "features": merged, "ai": True}
