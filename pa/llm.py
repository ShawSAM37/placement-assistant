"""LLM access: provider switching lives in providers.py; this adds scrubbing and JSON handling."""
import json
import re

from . import providers
from .providers import RateLimited  # re-exported: callers catch llm.RateLimited

_PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?\d{10}(?!\d)")
_REGNO = re.compile(r"\b\d{2}[A-Z]{3}\d{4}\b")


def scrub(text: str) -> str:
    """Remove phone numbers and VIT registration numbers before text leaves the machine."""
    return _REGNO.sub("[REGNO]", _PHONE.sub("[PHONE]", text or ""))


def chat(messages, max_tokens=3000, temperature=0.1) -> str:
    return providers.chat_ex(messages, max_tokens=max_tokens, temperature=temperature)[0]


def extract_json(text: str):
    """Pull the first valid JSON object out of a model reply."""
    text = re.sub(r"```(?:json)?", "", text)
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text[m.start():])
            return obj
        except ValueError:
            continue
    raise ValueError(f"no JSON object in model reply: {text[:200]!r}")


def ask_json(system: str, user: str, **kw):
    """Ask for JSON. A reply that isn't valid JSON gets one nudge on the same provider, then the
    request moves on to the next provider."""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    skip, last = set(), None
    for _ in range(len(providers.ordered()) + 1):
        reply, name = providers.chat_ex(msgs, skip=skip, **kw)
        try:
            return extract_json(reply)
        except ValueError as e:
            last = e
        nudge = msgs + [{"role": "assistant", "content": reply},
                        {"role": "user", "content": "Reply again with ONLY the JSON object, no other text."}]
        try:
            return extract_json(providers.chat_ex(nudge, only=name, **kw)[0])
        except (ValueError, RateLimited) as e:
            last = e
        skip.add(name)
    raise RuntimeError(f"no provider returned valid JSON: {last}")
