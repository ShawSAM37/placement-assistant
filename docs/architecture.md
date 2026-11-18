# Architecture

## Pipeline

1. **Fetch** (`pa/mailbox.py`): IMAP, read-only. Remembers the last seen UID; reconnects if Gmail drops the connection.
   Converts HTML to text (keeping link URLs) and extracts text from `.xlsx` / `.csv` attachments, because shortlists
   are usually spreadsheets.
2. **Sort** (`pa/sorter.py`, no AI): classifies each mail from the sender and subject.

   | Class | Example subject | Handling |
   |---|---|---|
   | `REGISTRATION` | `<Company> Dream Core Offer Registration - 2027 Batch` | AI extracts eligibility (the only class that costs a request) |
   | `SELECTION` | `Congratulations!! <Company> … Selection List` | check my Neo ID |
   | `SHORTLIST` | `<Company> next round shortlist` | check my Neo ID |
   | `SCHEDULE` | `<Company> Online Test is scheduled on 14th Nov 2026 by 5 pm` | parse company, date, time from the subject |
   | `NOTICE` | `Guidelines for …` | forward the subject |
   | `PROMO` | webinars, hackathons, contests | ignore |
   | `IGNORE` | other senders, other batch, other programme (MBA, M.Tech…) | ignore |

   Repeats (`Re:`, `Reminder:`, `Urgent:`) of a drive already held are skipped without a model request.
3. **Route** (`pa/pipeline.py`): applies the personalisation (am I on the list?), de-duplicates events, and sends only
   new drive announcements to the model.
4. **Extract** (`pa/extract.py`): the model returns a fixed JSON schema (company, role, CTC, deadline, CGPA / 10th /
   12th cut-offs, branches, backlogs, batch, apply link / email, other conditions). Unknown means `null`, never a guess.
5. **Decide** (`pa/eligibility.py`): plain Python applies those rules to `profile.yaml`.
   Verdicts: ✅ ELIGIBLE, ❌ NOT_ELIGIBLE, ❓ NEEDS_CHECK, ⌛ EXPIRED.
   Branches listed for another programme ("M.Tech CSE") do not match a B.Tech student.
6. **Notify and approve** (`pa/bot.py`, `pa/telegram.py`): long-polling Telegram bot with inline buttons.
7. **Apply** (`pa/apply.py`, `pa/formflow.py`): email via SMTP, or an interactive Google-Form run; both end in an
   explicit approval and are no-ops while `PA_ALLOW_SUBMIT=0`.

## Modules

| File | Role |
|---|---|
| `pa/config.py` | environment / `.env` settings |
| `pa/db.py` | SQLite: `mails`, `drives`, `events`, `actions`, `answers`, `kv` |
| `pa/mailbox.py` | IMAP fetch, HTML/attachment → text |
| `pa/sorter.py` | rule-based classifier, date/time parsing, Neo ID matching |
| `pa/extract.py` | LLM extraction prompt and clean-up |
| `pa/providers.py` | free-LLM provider switcher with cooldowns |
| `pa/llm.py` | privacy scrubbing, JSON handling on top of the switcher |
| `pa/eligibility.py` | profile + deterministic eligibility check |
| `pa/pipeline.py` | routing: sorter → (AI only where needed) → DB |
| `pa/apply.py` | email route; steppable Google-Form browser session |
| `pa/formflow.py` | interactive form-filling state machine |
| `pa/bot.py`, `pa/telegram.py` | Telegram UI, approvals, background scanning |

## Design decisions

- **Rules first, AI only where text is free-form.** Cheaper, faster, deterministic, and it keeps working inside free
  rate limits.
- **The model reads, code decides.** Eligibility is never a model judgement.
- **Dry-run by default; approval is a separate, explicit step.** Previews show exactly what would be sent.
- **Unknown stays unknown.** Missing profile values and unparseable rules produce ❓, not a guess.
- **Restart-safe.** The last mail position, cooldowns, remembered answers, announced flags and queued mail are in
  SQLite; on startup the bot announces anything stored but unsent.
- **Background scanning.** Scans run on a thread so the bot keeps answering Telegram during a long scan.

## Database (`data/placement.db`)

| Table | Holds |
|---|---|
| `mails` | every mail seen (`state`: new / done / skipped / failed) |
| `drives` | extracted drives, verdict, reasons, status (new / notified / skipped / applied) |
| `events` | tests, interviews, selections, notices; `announced`, `mine` flags |
| `actions` | log of applications and reminders |
| `answers` | remembered form answers, keyed by the normalised question text |
| `kv` | last UID, provider cooldowns and usage counters, first-run flag |

## Adapting to another college

Most of the work is in `pa/sorter.py`:

1. **Who counts as the placement cell:** `SENDER_RE` (address or display name containing `cdc` / `placement`
   on your college domain).
2. **Subject vocabulary:** `EVENTS` (test / interview / PPT wording), `_CAT_CUT` (words that end the company name),
   `REG_RE` (what a drive announcement looks like), `PROMO_RE`, `NOTICE_RE`, `PROGRAMS` (programme keywords).
3. **Selection IDs:** `NEO_RE` matches VIT's `Y1A4K4M2` style IDs (letter, digit ×4). Change it to your college's
   student-ID format, or to your registration-number pattern.
4. Add subjects from your own inbox as cases in `tests/test_sorter.py` (company names are public; strip anything
   personal) and iterate until they pass.
5. The extraction prompt (`pa/extract.py`) is generic, but check it against a few of your drive mails with
   `python -m pa extract-file`.

## Testing

`python -m pytest` runs 141 offline tests: the sorter on real-style subjects, the eligibility rules, the provider
switcher with simulated limits and failures, the pipeline, and the whole form flow in a real headless browser against
`demo/placement_form.html` (a two-page replica with Google-Forms-style validation). Nothing touches the network.
