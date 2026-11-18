# Setup

## 1. Requirements

- Python 3.11+ (developed on 3.13; also runs on 3.14 under Termux)
- A Gmail / Google Workspace mailbox you can read over IMAP
- A Telegram account
- Optional: a desktop machine with Chromium via Playwright for form filling

```bash
git clone https://github.com/ShawSAM37/placement-assistant.git
cd placement-assistant
pip install -r requirements.txt
playwright install chromium     # only if you want form filling
```

## 2. Gmail app password

The bot reads mail over IMAP with an **app password** (a 16-character password Google generates for one program;
it never needs your real password and you can revoke it any time).

1. Turn on 2-Step Verification for the account.
2. Open <https://myaccount.google.com/apppasswords>, create one named e.g. `placement-assistant`.
3. Put it in `.env` as `GMAIL_APP_PASSWORD` (spaces are fine).

**College accounts:** a Google Workspace admin may disable app passwords or IMAP. If so, set a Gmail filter on the
college mailbox to forward placement mail to a personal Gmail and use *that* address and app password instead; the
sorter works on whichever mailbox you point it at.

The bot only reads (`BODY.PEEK`, read-only `INBOX`), never marks anything as read. SMTP (the same password) is used
only to send an email application after you approve it.

## 3. Telegram bot

1. In Telegram message **@BotFather** → `/newbot` → copy the token into `.env` as `TELEGRAM_BOT_TOKEN`.
2. Open your new bot, press **Start**, send "hi".
3. Run `python -m pa telegram-id` and put the number it prints in `.env` as `TELEGRAM_CHAT_ID`.

Only that chat id can control the bot; messages from anyone else are ignored.

## 4. Your profile

```bash
cp profile.example.yaml profile.yaml
```

Fill in name, registration number, **`neo_id`** (the ID your placement cell uses in selection / shortlist lists),
CGPA, 10th/12th percentages, current backlogs, batch year and the branch names a mail might use for you.
Blank or `null` values are treated as *unknown*: a drive that depends on one shows ❓ instead of being guessed.

`resume_path` is attached to approved email applications and uploaded to forms.
`extra:` holds anything forms commonly ask (date of birth, links, skills); the model matches them to questions.

```bash
python -m pa check-profile
```

## 5. Configuration (`.env`)

```bash
cp .env.example .env
```

| Variable | Default | Meaning |
|---|---|---|
| `GMAIL_USER`, `GMAIL_APP_PASSWORD` | – | mailbox (IMAP read, SMTP send) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | – | the bot and the only chat allowed to use it |
| `PA_ALLOW_SUBMIT` | `0` | `0` = dry run; `1` = approvals really send / submit |
| `PA_SCAN_MINUTES` | `10` | how often to check mail |
| `PA_LOOKBACK_DAYS` | `14` | how far back the first scan looks |
| `PA_PROVIDER_ORDER` | `kilo,llm7,openrouter,groq,gemini,axforge,nvidia,ovh` | LLM providers, in priority order |
| `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `AXFORGE_API_KEY`, `NVIDIA_API_KEY`, `LLM7_API_KEY` | – | optional keys; a provider without a key (and without an anonymous mode) is skipped |
| `PA_MODEL_<NAME>` | – | override one provider's model, e.g. `PA_MODEL_KILO` |
| `PA_ASK_SENSITIVE` | `0` | `1` = ask for Aadhaar / PAN-style fields in Telegram instead of leaving them to you |
| `PA_BROWSER_CHANNEL` | – | use an installed browser for forms (`chrome`, `msedge`) |
| `PA_PROFILE`, `PA_DB` | `profile.yaml`, `data/placement.db` | alternative file locations |

## 6. Run

```bash
python -m pa run          # the bot (scans every PA_SCAN_MINUTES, answers Telegram)
python -m pa scan         # one mail pass without Telegram (debugging)
python -m pa providers    # which LLM providers are ready / resting
python -m pa llm-test     # one tiny request through the provider chain
python -m pa form-test    # fill the demo form with the real model, answering in the terminal
python -m pa extract-file tests/samples/acme_drive.txt   # extraction + eligibility on a saved mail
python -m pytest          # offline tests
```

On the first scan the bot is deliberately quiet about old mail (past events and drives that are not for you are
skipped), then announces only what is still open.

## 7. Going live

1. Keep `PA_ALLOW_SUBMIT=0` and tap **Apply** on a few real drives; read the previews.
2. When they look right, set `PA_ALLOW_SUBMIT=1` and restart. `/mode` shows which mode you are in.

## 8. Keeping it running

- **Windows:** create a Task Scheduler task that runs `python -m pa run` at log-on with "restart on failure".
- **Linux / Raspberry Pi:** a `systemd` user service with `Restart=always`.
- **Android phone:** see [phone.md](phone.md).

Only ever run **one** copy of the bot per Telegram bot token; two copies fight over the same updates.
After a restart nothing is lost: mail is picked up from the last seen message and anything stored but not yet
announced is announced on startup.
