"""Provider switcher, with HTTP replaced by a scripted fake (no network)."""
import json
import time

import httpx
import pytest

from pa import db, llm, providers

KEY_ENVS = ["KILO_API_KEY", "LLM7_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY",
            "AXFORGE_API_KEY", "NVIDIA_API_KEY", "OVH_API_KEY"]


class Resp:
    def __init__(self, status=200, content="OK", headers=None, text=None):
        self.status_code, self.headers = status, headers or {}
        self._content = content
        self.text = text if text is not None else (content if status != 200 else "")

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    for k in KEY_ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PA_PROVIDER_ORDER", "kilo,llm7,ovh")
    monkeypatch.setattr(providers, "_last_call", {})
    monkeypatch.setattr(time, "sleep", lambda s: None)


def script(monkeypatch, routes):
    """routes: {url fragment: Resp | Exception | list of those (consumed in order)}. Returns the call log."""
    log = []

    def fake_post(url, json=None, headers=None, timeout=None, **k):
        log.append((url, dict(headers or {}), json))
        for frag, r in routes.items():
            if frag in url:
                r = r.pop(0) if isinstance(r, list) else r
                if isinstance(r, Exception):
                    raise r
                return r
        raise AssertionError(f"unexpected call to {url}")
    monkeypatch.setattr(httpx, "post", fake_post)
    return log


def test_normal_call_uses_first_provider_and_counts_usage(monkeypatch):
    log = script(monkeypatch, {"kilo": Resp(content="hi")})
    assert providers.chat_ex([{"role": "user", "content": "x"}]) == ("hi", "kilo")
    assert len(log) == 1 and providers.usage_today("kilo") == 1


def test_rate_limit_switches_provider_in_same_request(monkeypatch):
    log = script(monkeypatch, {"kilo": Resp(429, headers={"Retry-After": "90"}, text="slow down"),
                               "llm7": Resp(content="from llm7")})
    assert providers.chat_ex([{"role": "user", "content": "x"}]) == ("from llm7", "llm7")
    left = providers.cooling_until("kilo") - time.time()
    assert 80 < left <= 95
    # next request skips kilo entirely while it rests (no wasted call)
    providers.chat_ex([{"role": "user", "content": "y"}])
    assert [u for u, *_ in log].count("https://api.kilo.ai/api/gateway/chat/completions") == 1


def test_daily_limit_rests_until_reset(monkeypatch):
    reset_ms = str(int((time.time() + 5 * 3600) * 1000))
    script(monkeypatch, {"kilo": Resp(429, headers={"X-RateLimit-Reset": reset_ms},
                                      text='{"error":"Rate limit exceeded: free-models-per-day"}'),
                         "llm7": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    assert 4.9 * 3600 < providers.cooling_until("kilo") - time.time() < 5.1 * 3600
    assert "daily limit" in providers.cooldown_reason("kilo")


@pytest.mark.parametrize("status,min_hours", [(403, 23), (401, 23), (402, 11), (404, 5)])
def test_hard_failures_rest_for_hours(monkeypatch, status, min_hours):
    script(monkeypatch, {"kilo": Resp(status, text="nope"), "llm7": Resp(content="ok")})
    assert providers.chat_ex([{"role": "user", "content": "x"}])[1] == "llm7"
    assert providers.cooling_until("kilo") - time.time() > min_hours * 3600


def test_network_error_and_5xx_fall_through(monkeypatch):
    script(monkeypatch, {"kilo": httpx.ConnectError("boom"), "llm7": Resp(503, text="down"),
                         "ovh": Resp(content="ovh answered")})
    assert providers.chat_ex([{"role": "user", "content": "x"}]) == ("ovh answered", "ovh")
    assert providers.cooling_until("kilo") > time.time() and providers.cooling_until("llm7") > time.time()


def test_empty_reply_counts_as_failure(monkeypatch):
    script(monkeypatch, {"kilo": Resp(content="   "), "llm7": Resp(content="real")})
    assert providers.chat_ex([{"role": "user", "content": "x"}])[1] == "llm7"


def test_all_providers_limited_raises_with_reset_and_makes_no_calls(monkeypatch):
    script(monkeypatch, {"kilo": Resp(429, text="x"), "llm7": Resp(429, text="x"), "ovh": Resp(429, text="x")})
    with pytest.raises(llm.RateLimited) as e:
        providers.chat_ex([{"role": "user", "content": "x"}])
    assert "UTC" in str(e.value)
    log = script(monkeypatch, {})            # any network call from here on would fail the test
    with pytest.raises(llm.RateLimited):
        providers.chat_ex([{"role": "user", "content": "x"}])
    assert log == []


def test_cooldown_survives_restart(monkeypatch):
    script(monkeypatch, {"kilo": Resp(429, headers={"Retry-After": "600"}, text="x"), "llm7": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    monkeypatch.setattr(providers, "_last_call", {})          # simulate a fresh process; the DB is kept
    assert providers.cooling_until("kilo") > time.time() + 500


def test_expired_cooldown_is_used_again(monkeypatch):
    providers.set_cooldown("kilo", -5, "old")
    script(monkeypatch, {"kilo": Resp(content="back")})
    assert providers.chat_ex([{"role": "user", "content": "x"}])[1] == "kilo"


def test_keyed_providers_need_a_key_and_follow_order(monkeypatch):
    monkeypatch.setenv("PA_PROVIDER_ORDER", "kilo,groq,openrouter")
    monkeypatch.setenv("GROQ_API_KEY", "gk")
    monkeypatch.setenv("OPENROUTER_API_KEY", "ok")
    log = script(monkeypatch, {"kilo": Resp(429, text="x"), "groq": Resp(content="g")})
    assert providers.chat_ex([{"role": "user", "content": "x"}])[1] == "groq"
    assert log[1][1]["Authorization"] == "Bearer gk"
    assert [p.name for p in providers.ordered() if p.usable] == ["kilo", "groq", "openrouter"]


def test_provider_without_key_is_skipped(monkeypatch):
    monkeypatch.setenv("PA_PROVIDER_ORDER", "groq,kilo")
    log = script(monkeypatch, {"kilo": Resp(content="k")})
    assert providers.chat_ex([{"role": "user", "content": "x"}])[1] == "kilo"
    assert all("groq" not in u for u, *_ in log)


def test_no_usable_provider_is_a_config_error(monkeypatch):
    monkeypatch.setenv("PA_PROVIDER_ORDER", "groq")
    with pytest.raises(RuntimeError, match="No LLM provider"):
        providers.chat_ex([{"role": "user", "content": "x"}])


def test_auth_header_modes(monkeypatch):
    monkeypatch.setenv("PA_PROVIDER_ORDER", "ovh")
    log = script(monkeypatch, {"ovh": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    assert "Authorization" not in log[0][1]            # OVH anonymous tier must send no auth header
    monkeypatch.setenv("PA_PROVIDER_ORDER", "llm7")
    log = script(monkeypatch, {"llm7": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    assert log[0][1]["Authorization"] == "Bearer anonymous"   # LLM7 drops header-less requests


def test_per_minute_spacing_waits_for_ovh(monkeypatch):
    monkeypatch.setenv("PA_PROVIDER_ORDER", "ovh")
    slept = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    script(monkeypatch, {"ovh": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    assert slept == []
    providers.chat_ex([{"role": "user", "content": "y"}])      # immediately again: must wait ~31s
    assert slept and 25 < slept[0] <= 31


def test_model_override_env(monkeypatch):
    monkeypatch.setenv("PA_MODEL_KILO", "some/other-model")
    log = script(monkeypatch, {"kilo": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    assert log[0][2]["model"] == "some/other-model"


def test_ask_json_moves_on_when_a_provider_cannot_produce_json(monkeypatch):
    script(monkeypatch, {"kilo": [Resp(content="Sure! Here is a summary."), Resp(content="still prose")],
                         "llm7": Resp(content='noise {"company": "Acme", "min_cgpa": 7.5} trailing')})
    assert llm.ask_json("sys", "user") == {"company": "Acme", "min_cgpa": 7.5}


def test_ask_json_nudge_on_same_provider_works(monkeypatch):
    log = script(monkeypatch, {"kilo": [Resp(content="not json"), Resp(content='{"ok": true}')]})
    assert llm.ask_json("sys", "user") == {"ok": True}
    assert len(log) == 2 and log[1][2]["messages"][-1]["content"].startswith("Reply again")


def test_ask_json_all_providers_limited_propagates_rate_limit(monkeypatch):
    script(monkeypatch, {"kilo": Resp(429, text="x"), "llm7": Resp(429, text="x"), "ovh": Resp(429, text="x")})
    with pytest.raises(llm.RateLimited):
        llm.ask_json("sys", "user")


def test_status_report(monkeypatch):
    script(monkeypatch, {"kilo": Resp(429, headers={"Retry-After": "120"}, text="x"), "llm7": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}])
    text = providers.format_status()
    assert "kilo" in text and "resting until" in text and "llm7" in text and "✅ ready" in text
    monkeypatch.setenv("PA_PROVIDER_ORDER", "groq")
    assert "needs a key" in providers.format_status()


def test_classify_daily_vs_minute_limits():
    sec, why = providers.classify(429, "Rate limit exceeded: free-models-per-day", {})
    assert sec > 60 and why.startswith("daily limit")
    sec, why = providers.classify(429, "too many requests", {})
    assert sec == 60 and why.startswith("rate limited")
    assert providers.classify(500, "oops", {})[0] == 300


def test_scrub_still_removes_personal_numbers():
    assert "9876543210" not in llm.scrub("call 9876543210") and "23ABC0001" not in llm.scrub("23ABC0001")


def test_json_roundtrip_of_log_payload(monkeypatch):
    log = script(monkeypatch, {"kilo": Resp(content="ok")})
    providers.chat_ex([{"role": "user", "content": "x"}], max_tokens=77)
    assert json.dumps(log[0][2])
    assert log[0][2]["max_tokens"] == providers.MIN_TOKENS          # small budgets are raised for reasoning models
    providers.chat_ex([{"role": "user", "content": "x"}], max_tokens=4000)
    assert log[1][2]["max_tokens"] == 4000
