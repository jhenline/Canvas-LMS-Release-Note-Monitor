"""Configuration loaded from .env (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.4-mini").strip() or "gpt-5.4-mini"
ORG_CONTEXT = os.getenv(
    "ORG_CONTEXT",
    "A university Canvas LMS administration and instructional technology team "
    "supporting faculty and students.",
).strip()

SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY", "").strip()
EMAIL_FROM = os.getenv("EMAIL_FROM", "").strip()
EMAIL_TO = [e.strip() for e in os.getenv("EMAIL_TO", "").split(",") if e.strip()]

DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://localhost:5050").rstrip("/")
DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT", "5050"))

API_BASE = "https://community.instructure.com/api/v2"
CATEGORY_ID = int(os.getenv("CATEGORY_ID", "178"))
DEFAULT_BACKFILL_DAYS = int(os.getenv("DEFAULT_BACKFILL_DAYS", "90"))
RECENT_WINDOW_DAYS = int(os.getenv("RECENT_WINDOW_DAYS", "60"))  # weekly runs re-check posts this recent

DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "release_notes.db")))

TAGS = [
    "Gradebook", "Assignments", "Quizzes", "Discussions", "Rubrics",
    "Admin", "Accessibility", "AI/IgniteAI", "Mobile", "Studio",
    "Integrations/LTI", "Pages & Files", "Courses & People", "Other",
]

# Newsletter drafting (copy/paste into your email campaign tool)
NEWSLETTER_AUDIENCE = os.getenv("NEWSLETTER_AUDIENCE", "Cal State LA faculty and students").strip()
NEWSLETTER_FROM = os.getenv("NEWSLETTER_FROM", "").strip()   # sign-off, e.g. "The CETL Tech Team"
