# Placement Assistant

A self-hosted Telegram bot that watches a student mailbox for campus-placement mail, works out whether **you**
are eligible, and helps you apply — **but never applies without your explicit tap**.

Built for VIT's Career Development Centre (CDC) mail format, but the pieces are generic and the rules are
easy to adapt (see [Adapting to another college](docs/architecture.md#adapting-to-another-college)).

> **Status:** a working prototype that runs 24/7 on a phone (Termux) or any always-on machine. It is dry-run by
> default: nothing is ever really sent or submitted until you switch `PA_ALLOW_SUBMIT=1`.

## What it does

```
Gmail (IMAP, read-only) ─┐
                         ├─► rule sorter (no AI) ─┬─ ignore: other batch / other programme / promos
Text you paste or        │   pa/sorter.py         ├─ selection list / shortlist ─► is MY Neo ID in it?   (no AI)
forward from a portal ───┘                        ├─ test / interview / PPT ──────► date + time from the subject (no AI)
                                                  ├─ CDC notice ──────────────────► forwarded as-is        (no AI)
                                                  └─ new drive announcement ──────► AI extracts the rules  (1 request)
                                                                                         │
                                  eligibility check (plain code: CGPA, branch, backlogs…) ◄┘
                                                         │
              Telegram: 🆕 drive card  [Apply] [Skip] ──► preview ──► [✅ Submit] [Cancel]   ◄── your final approval
```

- **Mail sorting by rules.** Subjects from a placement cell are very regular, so rules handle almost everything.
  Only brand-new drive announcements go to a language model (on one real inbox: 444 mails → 61 model requests).
- **Eligibility in code, not by AI.** The model only *reads* the rules out of the mail; plain Python applies them
  to your profile. Anything unclear is shown as ❓ *needs check* rather than guessed.
- **Selection / shortlist detection.** Placement cells list students by an ID in mail bodies and `.xlsx`
  attachments; the bot checks for yours and stays silent unless you are on the list.
- **Free LLMs with automatic fail-over.** Works with providers that need no login (Kilo, LLM7, OVH) and any you add
  keys for; a rate-limited provider rests and the next one answers in the same request.
- **Interactive Google-Form filling.** Fills what your profile knows, asks *you* the rest in Telegram, shows
  screenshots of every page, and waits for your approval. ([details](docs/forms.md))
- **Email applications.** Drafts the email, shows it, sends only after your approval.
- **Runs anywhere.** PC, a Raspberry Pi, a VPS, or an Android phone via Termux. ([phone guide](docs/phone.md))

## Quick start

```bash
git clone https://github.com/ShawSAM37/placement-assistant.git
cd placement-assistant
pip install -r requirements.txt

cp profile.example.yaml profile.yaml      # your details, CGPA, branch, Neo ID …
cp .env.example .env                      # Gmail app password, Telegram bot token + chat id

python -m pa check-profile                # sanity check
python -m pytest                          # optional: 141 offline tests
python -m pa run                          # start the bot
```

Full walkthrough (Gmail app password, creating the Telegram bot, finding your chat id):
**[docs/setup.md](docs/setup.md)**.

## Telegram commands

| Command | What it does |
|---|---|
| `/scan` | check mail now |
| `/drives`, `/drive <id>` | open drives / details |
| `/profile` | what the bot knows about you |
| `/mode` | dry-run or live |
| `/providers` | free LLM providers, who is resting, usage today |
| `/formtest [url]` | try the form filler on the built-in demo form (or a link); never submits |
| `/cancel` | stop the form being filled |
| `/answers`, `/forget <n\|all>` | answers remembered for forms |

Paste or forward any announcement (for example from a portal that has no API) and it is processed like mail.

## Safety model

- **Nothing is sent without your tap.** Every application ends in an explicit approval, and the default
  `PA_ALLOW_SUBMIT=0` turns even that into a dry run.
- **Secrets stay local.** `.env`, `profile.yaml` and `data/` are git-ignored. See [SECURITY.md](SECURITY.md) for what
  is sent to third parties (mail text goes to whichever free LLM provider answers; phone and registration numbers are
  stripped first).
- **Only your Telegram chat can control the bot.**
- **Sensitive form fields** (Aadhaar, PAN, bank, OTP …) are left for you by default.
- **No guessing:** preference questions (expected CTC, preferred location …) are always asked; declarations are never
  ticked without your tap.

## Documentation

| | |
|---|---|
| [docs/setup.md](docs/setup.md) | install, credentials, configuration, running |
| [docs/architecture.md](docs/architecture.md) | pipeline, modules, database, adapting to another college |
| [docs/providers.md](docs/providers.md) | free LLM providers, limits, adding one |
| [docs/forms.md](docs/forms.md) | the interactive Google-Form flow and its rules |
| [docs/phone.md](docs/phone.md) | running 24/7 on an Android phone with Termux |
| [SECURITY.md](SECURITY.md) | what stays local, what leaves, reporting issues |

## Limitations

- Tuned to VIT CDC mail. Other colleges need sorter rules adjusted.
- Google Forms support is tested on a faithful local replica, not against live forms (needs a signed-in browser
  profile: `python -m pa login-browser`). Google's own file-upload picker is best-effort.
- Selection lists that are images or PDFs can't be read.
- Form filling needs a desktop browser engine (Playwright); on Android only the mail/eligibility/notification
  side runs, and the bot sends you the form link instead.
- Free LLM tiers are rate-limited and may log prompts; see [SECURITY.md](SECURITY.md).

## Disclaimer

Independent project, not affiliated with or endorsed by VIT or any employer. You are responsible for following your
institution's placement rules and the terms of every site you use it with. Automating applications can go wrong; keep
the dry-run default until you have watched it behave on real drives, and always read the preview before approving.

## License

[MIT](LICENSE)

## Author

Sameer Shaw — [shawsam37.github.io](https://shawsam37.github.io) · [GitHub](https://github.com/ShawSAM37)
