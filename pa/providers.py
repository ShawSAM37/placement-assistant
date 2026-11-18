"""Free-LLM provider switcher.

Tries providers in priority order. When one hits a limit (or errors, or times out) it is put
on a cooldown and the next provider is used, within the same request. Cooldowns are stored in
the DB so a restart does not forget them.

Providers that need NO account: kilo, llm7, ovh (anonymous tier). The others are used only
when you add a key for them in .env (they are skipped otherwise).
"""
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx

from . import config, db


class RateLimited(RuntimeError):
    """Every usable provider is cooling down / out of quota. Mails stay queued until `reset_utc`."""

    def __init__(self, reset_utc: str):
        super().__init__(f"All free LLM providers are rate-limited; earliest retry {reset_utc} UTC")
        self.reset_utc = reset_utc


@dataclass
class Provider:
    name: str
    base_url: str
    model: str
    key_env: str = ""            # env var that holds an API key ("" = keys not supported)
    anon: str = ""               # "" = key required | "none" = no auth header | "dummy" = placeholder bearer
    min_interval: float = 0.0    # seconds between calls (for per-minute caps)
    extra_headers: dict = field(default_factory=dict)
    note: str = ""

    @property
    def key(self) -> str:
        return os.environ.get(self.key_env, "").strip() if self.key_env else ""

    @property
    def usable(self) -> bool:
        return bool(self.key) or bool(self.anon)

    @property
    def mode(self) -> str:
        return "key" if self.key else ("no login" if self.anon else "needs key")

    def headers(self) -> dict:
        h = dict(self.extra_headers)
        if self.key:
            h["Authorization"] = f"Bearer {self.key}"
        elif self.anon == "dummy":
            h["Authorization"] = "Bearer anonymous"
        return h

    def model_id(self) -> str:
        return os.environ.get(f"PA_MODEL_{self.name.upper()}", "").strip() or self.model


def _registry() -> dict:
    ps = [
        Provider("kilo", "https://api.kilo.ai/api/gateway", "kilo-auto/free", "KILO_API_KEY", anon="dummy",
                 note="no login, 200 req/hr"),
        Provider("llm7", "https://api.llm7.io/v1", "gpt-oss:20b", "LLM7_API_KEY", anon="dummy",
                 note="no login (free token raises limits)"),
        Provider("openrouter", "https://openrouter.ai/api/v1", config.PA_MODEL, "OPENROUTER_API_KEY",
                 extra_headers={"X-Title": "placement-assistant"}, note="free tier: 50 req/day"),
        Provider("groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY",
                 note="free key at console.groq.com"),
        Provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash",
                 "GEMINI_API_KEY", note="free key at aistudio.google.com"),
        Provider("axforge", "https://api.axforge.ai/v1", "qwen3.8-27b", "AXFORGE_API_KEY",
                 note="3M tokens / 30 days"),
        Provider("nvidia", "https://integrate.api.nvidia.com/v1", "nvidia/nemotron-3-ultra-550b-a55b",
                 "NVIDIA_API_KEY", note="NVIDIA developer key"),
        Provider("ovh", "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1", "gpt-oss-120b", "OVH_API_KEY",
                 anon="none", min_interval=31, note="no login, 2 req/min"),
    ]
    return {p.name: p for p in ps}


MIN_TOKENS = 1500
DEFAULT_ORDER = "kilo,llm7,openrouter,groq,gemini,axforge,nvidia,ovh"
_last_call: dict[str, float] = {}


def ordered() -> list[Provider]:
    reg = _registry()
    names = [n.strip() for n in (os.environ.get("PA_PROVIDER_ORDER") or DEFAULT_ORDER).split(",") if n.strip()]
    return [reg[n] for n in names if n in reg]


# ----------------------------------------------------------------- cooldown state
def cooling_until(name: str) -> float:
    v = db.kv_get(f"cool:{name}")
    return float(v) if v else 0.0


def cooldown_reason(name: str) -> str:
    return db.kv_get(f"why:{name}", "")


def set_cooldown(name: str, seconds: float, reason: str):
    db.kv_set(f"cool:{name}", time.time() + seconds)
    db.kv_set(f"why:{name}", reason)


def clear_cooldown(name: str):
    db.kv_set(f"cool:{name}", 0)
    db.kv_set(f"why:{name}", "")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def usage_today(name: str) -> int:
    return int(db.kv_get(f"use:{_today()}:{name}", 0))


def _bump_usage(name: str):
    db.kv_set(f"use:{_today()}:{name}", usage_today(name) + 1)


def _until_utc_midnight() -> float:
    now = datetime.now(timezone.utc)
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - now).total_seconds() + 60


class ProviderError(Exception):
    def __init__(self, cooldown: float, reason: str):
        super().__init__(reason)
        self.cooldown, self.reason = cooldown, reason


def classify(status: int, text: str, headers) -> tuple[float, str]:
    """HTTP failure -> (seconds to rest this provider, reason)."""
    low = (text or "").lower()
    snippet = f"HTTP {status}: {(text or '')[:120]!r}"
    if status == 429:
        if any(k in low for k in ("per-day", "per day", "daily", "quota", "exceeded your current")):
            reset = str(headers.get("X-RateLimit-Reset", ""))
            if reset.isdigit():
                v = int(reset)
                secs = (v / 1000 if v > 1e12 else v) - time.time()
                if secs > 0:
                    return secs + 30, "daily limit: " + snippet
            return _until_utc_midnight(), "daily limit: " + snippet
        ra = str(headers.get("Retry-After", ""))
        return (min(max(float(ra), 5), 3600) if ra.replace(".", "", 1).isdigit() else 60), "rate limited: " + snippet
    if status == 402:
        return 12 * 3600, "no credit: " + snippet
    if status in (401, 403):
        return 24 * 3600, "auth/gated: " + snippet
    if status in (400, 404, 422):
        return 6 * 3600, "bad request/model: " + snippet
    return 300, snippet                                  # 5xx and anything else


def call(p: Provider, messages, max_tokens=3000, temperature=0.1, timeout=90) -> str:
    url = p.base_url.rstrip("/") + "/chat/completions"
    # Reasoning models spend part of the budget "thinking"; a tiny budget returns empty text. Keep a floor.
    body = {"model": p.model_id(), "messages": messages, "max_tokens": max(max_tokens, MIN_TOKENS),
            "temperature": temperature}
    _last_call[p.name] = time.time()
    try:
        r = httpx.post(url, json=body, headers=p.headers(), timeout=timeout)
    except httpx.HTTPError as e:
        raise ProviderError(300, f"network error: {e!r}"[:160])
    if r.status_code != 200:
        raise ProviderError(*classify(r.status_code, r.text, r.headers))
    try:
        text = (r.json()["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, ValueError, TypeError):
        raise ProviderError(300, "unreadable response")
    if not text:
        raise ProviderError(120, "empty reply")
    _bump_usage(p.name)
    return text


def _ready_in(p: Provider) -> float:
    return max(0.0, p.min_interval - (time.time() - _last_call.get(p.name, 0.0)))


def _fmt_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")


def chat_ex(messages, skip=(), only=None, max_tokens=3000, temperature=0.1):
    """Returns (reply_text, provider_name). Raises RateLimited when nothing can serve the request."""
    skip = set(skip)
    while True:
        pool = [p for p in ordered() if p.usable and p.name not in skip and (only is None or p.name == only)]
        if not pool:
            raise RuntimeError("No LLM provider is usable: add a key in .env or enable a no-login provider "
                               "(PA_PROVIDER_ORDER).")
        now = time.time()
        live = [p for p in pool if cooling_until(p.name) <= now]
        if not live:
            raise RateLimited(_fmt_utc(min(cooling_until(p.name) for p in pool)))
        ready = [p for p in live if _ready_in(p) <= 0]
        p = ready[0] if ready else min(live, key=_ready_in)
        if _ready_in(p) > 0:
            time.sleep(_ready_in(p))
        try:
            return call(p, messages, max_tokens, temperature), p.name
        except ProviderError as e:
            set_cooldown(p.name, e.cooldown, e.reason)   # rest it, loop on to the next provider


def status() -> list[dict]:
    now = time.time()
    out = []
    for p in ordered():
        until = cooling_until(p.name)
        out.append({"name": p.name, "model": p.model_id(), "mode": p.mode, "note": p.note,
                    "usable": p.usable, "cooling": until > now, "until": _fmt_utc(until) if until > now else "",
                    "reason": cooldown_reason(p.name) if until > now else "", "used_today": usage_today(p.name)})
    return out


def format_status() -> str:
    lines = []
    for s in status():
        if not s["usable"]:
            state = f"🔑 needs a key ({s['note']})"
        elif s["cooling"]:
            state = f"⏳ resting until {s['until']} UTC - {s['reason'][:70]}"
        else:
            state = "✅ ready"
        lines.append(f"{s['name']:<10} {state}  [{s['mode']}, used today: {s['used_today']}]")
    return "\n".join(lines)
