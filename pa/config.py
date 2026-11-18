"""Settings, read from environment variables (and an optional .env file)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
load_dotenv(ROOT / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


GMAIL_USER = env("GMAIL_USER")                  # you@vitstudent.ac.in
GMAIL_APP_PASSWORD = env("GMAIL_APP_PASSWORD")  # 16-char app password (spaces ok)

OPENROUTER_API_KEY = env("OPENROUTER_API_KEY")
PA_MODEL = env("PA_MODEL", "google/gemma-4-31b-it:free")

TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = env("TELEGRAM_CHAT_ID")

SCAN_MINUTES = int(env("PA_SCAN_MINUTES", "10"))
LOOKBACK_DAYS = int(env("PA_LOOKBACK_DAYS", "14"))

# Safety switch. While "0" (default) nothing is ever really sent or submitted:
# after you approve, the bot only reports what it WOULD have done.
ALLOW_SUBMIT = env("PA_ALLOW_SUBMIT", "0") == "1"

# Sensitive form fields (Aadhaar, PAN, ...): 0 = tell you to fill them yourself, 1 = ask in Telegram
# (the reply is deleted right after use and never sent to an AI model).
ASK_SENSITIVE = env("PA_ASK_SENSITIVE", "0") == "1"

PROFILE_PATH = Path(env("PA_PROFILE", str(ROOT / "profile.yaml")))
BROWSER_PROFILE = DATA_DIR / "browser-profile"
BROWSER_CHANNEL = env("PA_BROWSER_CHANNEL") or None  # e.g. "chrome" or "msedge"
SHOTS_DIR = DATA_DIR / "shots"
SHOTS_DIR.mkdir(exist_ok=True)
