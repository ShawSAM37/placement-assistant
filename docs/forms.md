# Interactive Google-Form filling

Tap **Apply** on a drive whose link is a Google Form, or send `/formtest` to try the built-in demo form
(`demo/placement_form.html`). Add a link (`/formtest <url>`) to try a real form.

## Flow

1. The form opens in a headless Chromium (Playwright).
2. **Auto-fill.** For each page: answers you gave on earlier forms (*remembered*) first, then your profile
   (*profile*, one model request per page). A value is only used if it is valid for the question (a radio answer must be
   one of the listed options, a date is parsed, and so on).
3. **Asking you.** For every required question that is still blank the bot asks in Telegram, one at a time:
   - multiple choice: buttons; checkboxes toggle ☑/☐ in place, then **Done**
   - text / number: type a reply
   - dates: `15-08-2004`, `15/08/2004`, `2004-08-15`, `15 Aug 2004` all work
   - paragraphs: reply, or tap **✍️ Draft it for me**; the model writes 60–90 words from your profile only, and you tap
     **Use**, **Redo**, or type your own
   - every question also has **Skip** and **I'll fill it myself** (ends the run and sends the form link)
4. **Optional blanks** are offered once per page: **Answer them / Skip them**.
5. **Preview.** One screenshot per page, then a list of what was filled, tagged *profile*, *remembered*, *you* or
   *drafted by AI*, then what is blank, then **✅ Submit form / Cancel**. Nothing is submitted before that tap, and
   not at all while `PA_ALLOW_SUBMIT=0`.
6. If a required question is still blank the form would reject a submit, so only **Close** is offered, with the link.

## Rules

- **Preference questions** (preferred location, expected CTC / salary, notice period, willingness to relocate, …) are
  always asked, never inferred. Your answer is remembered afterwards.
- **Declarations and consents** are never ticked without your tap on *Yes, tick it*.
- **Sensitive fields** (Aadhaar, PAN, passport, bank account, OTP …) are left for you by default. With
  `PA_ASK_SENSITIVE=1` they are asked in Telegram instead; the reply goes straight into the form, is never sent to an
  AI model or remembered, and the bot deletes your message right after.
- **Resume:** uploaded from `resume_path` in the profile (works on plain file inputs; Google's own upload picker is
  best-effort).
- **Remembered answers** are stored locally for choice, text and date questions only (not paragraphs, consents,
  sensitive fields or files). `/answers` lists them, `/forget <n|all>` deletes them.
- **One form at a time**; `/cancel` stops it. Buttons of an old question can't answer a newer one. After 45 quiet
  minutes the form is closed (remembered answers make resuming quick).
- **No browser engine** (for example on Android): the bot sends you the form link instead.

## Signing in for real Google Forms

College forms usually require a Google sign-in. Run `python -m pa login-browser` once; it opens a visible browser,
you sign in, and the session is kept in `data/browser-profile/` (git-ignored). Treat that folder like a password.

## Limits

Tested against the local replica, which mimics Google Forms' structure and required-question validation, not against
live forms. Question types supported: short text, paragraph, date, multiple choice, checkboxes, dropdown, file upload.
Not supported: grids, time, linear scale, "Other:" free-text options.
