# Free LLM providers and the switcher

`pa/providers.py` talks to OpenAI-compatible chat endpoints and tries them in priority order. A provider that hits a
limit, errors, times out, or returns nothing is put on a **cooldown** and the next one answers *within the same
request*. Cooldowns are stored in the database, so a restart does not forget them. If every provider is resting,
mails simply stay queued and are retried on the next scan.

## Built-in providers

Source list: <https://github.com/mnfst/awesome-free-llm-apis>. Limits change often; check each provider.

| Name | Needs | Notes |
|---|---|---|
| `kilo` | nothing | no login; auto-routed free models; ~200 requests/hour |
| `llm7` | nothing (free token optional) | anonymous `turbo` models; a placeholder bearer header is required |
| `ovh` | nothing (key optional) | anonymous tier, 2 requests/minute per IP; **must be sent with no auth header** |
| `openrouter` | free key | free models only; the free tier allows a small number of requests per day |
| `groq` | free key | |
| `gemini` | free key | |
| `axforge` | free key | |
| `nvidia` | developer key | |

A provider without a key (and without an anonymous mode) is skipped. Order is `PA_PROVIDER_ORDER`; override a
model with `PA_MODEL_<NAME>`.

Some free models are restricted to approved coding-agent apps and answer direct API calls with HTTP 403.
Don't spoof headers to get around that; use another model.

## How failures are handled

| Response | Cooldown |
|---|---|
| 429 with a daily-quota message | until the provider's reset time (or next UTC midnight) |
| 429 otherwise | `Retry-After` (default 60 s) |
| 401 / 403 | 24 h (auth or gated) |
| 402 | 12 h (no credit) |
| 400 / 404 / 422 | 6 h (bad request or model) |
| 5xx, network error, unreadable response | 5 min |
| empty reply | 2 min |

A reply that is not valid JSON gets one "reply with only the JSON" nudge on the same provider, then the request moves
on to the next provider. The token budget has a floor (1500), because reasoning models spend part of it thinking and
return nothing with a tiny budget.

Check the state any time with `/providers` in Telegram or `python -m pa providers`.

## Adding a provider

Any OpenAI-compatible `/chat/completions` endpoint works. Add a `Provider(...)` to `_registry()` in
`pa/providers.py` (name, base URL, default model, key env var, and `anon="dummy"` or `"none"` if it has an
anonymous mode) and put its name in `PA_PROVIDER_ORDER`. Add a case to `tests/test_providers.py`.

## Privacy note

Whichever provider answers sees the (scrubbed) mail text it was asked about. The no-login providers are anonymous
third parties, and free tiers may log or train on prompts. See [../SECURITY.md](../SECURITY.md).
