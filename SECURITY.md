# Security and privacy

This bot reads a mailbox and can send mail and submit forms for you. Treat it accordingly.

## What stays on your machine

- `.env` (mail app password, Telegram token, API keys), `profile.yaml` (personal details), `data/` (database,
  browser profile, screenshots) are **git-ignored** and never leave the host unless you copy them.
- The database holds the mail bodies it processed, your drives, remembered form answers and an action log. Treat
  `data/` like your mailbox. `data/browser-profile/` holds a signed-in Google session; treat it like a password.
- Mail access is read-only IMAP (`BODY.PEEK`, read-only `INBOX`).

## What leaves your machine

| To | What | When |
|---|---|---|
| Telegram | drive summaries, previews, screenshots of forms, your replies | always (that is the interface) |
| Whichever LLM provider answers | the text of a placement mail, scrubbed of phone and registration numbers; for form mapping, your profile fields; for a drafted answer, your profile and the question | when a new drive announcement is processed, a form page is filled, or you ask for a draft |
| Gmail (SMTP) | the email application | only after you approve it, and only when `PA_ALLOW_SUBMIT=1` |
| The form's site | your answers | only after you approve the final preview, and only when `PA_ALLOW_SUBMIT=1` |

The no-login LLM providers (Kilo, LLM7, OVH) are anonymous third parties; free tiers may log prompts or use them for
training. If that is not acceptable, remove them from `PA_PROVIDER_ORDER` and use a provider you trust, or a local
OpenAI-compatible server.

**Never sent to a model:** replies to sensitive-field questions (Aadhaar / PAN style), consent decisions, and the
resume file. Those replies are also deleted from the Telegram chat after use (`PA_ASK_SENSITIVE=1` only).

## Controls

- **Only your Telegram chat can control the bot.** Updates from any other chat or user are ignored (`TELEGRAM_CHAT_ID`).
- **Dry-run default.** `PA_ALLOW_SUBMIT=0` makes every approval a no-op report.
- **Explicit approval** precedes every send / submit; stale buttons cannot answer a newer question.
- **No guessing** of preferences, consents or sensitive values (see [docs/forms.md](docs/forms.md)).
- **Secrets are not logged.** Don't paste them into issues or chats either.

## If a secret leaks

- Gmail app password: revoke at <https://myaccount.google.com/apppasswords>.
- Telegram bot token: message **@BotFather** → `/revoke`.
- API keys: rotate at the provider.
- If you committed `.env` or `profile.yaml` by mistake, rotating the secrets is mandatory; deleting the file does not
  remove it from git history.

## Reporting a vulnerability

Please open a **private** security advisory on the GitHub repository (Security → Report a vulnerability) rather than
a public issue, and don't include real credentials or personal data in the report.

## Known limits

- Anyone with access to the host (root, an unlocked phone, a debuggable Termux over ADB) can read `.env`.
- Mail content is untrusted input. The sorter is rule-based and the extraction output is validated and clamped, but a
  hostile mail could still try to influence what the model extracts; the bot therefore never acts on model output
  without your approval, and an application link is shown to you before use.
- The form filler drives a real browser with your signed-in Google session; only point it at forms you intend to fill.
