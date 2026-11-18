"""Prepare and (after your approval) perform an application.

Two routes: reply-by-email (SMTP) and Google Form (Playwright). Both follow the same
rule: prepare -> show you a preview on Telegram -> only act after you confirm, and only
really send/submit when PA_ALLOW_SUBMIT=1.
"""
import smtplib
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from . import config, llm
from .eligibility import Profile


@dataclass
class Preview:
    kind: str                      # "email" | "form" | "manual"
    text: str                      # what to show the user
    payload: dict = field(default_factory=dict)
    screenshot: str | None = None
    session: object | None = None  # live browser session for forms
    screenshots: list = field(default_factory=list)  # one per form page


def _profile_facts(p: Profile) -> dict:
    d = dict(p.raw)
    d.pop("resume_path", None)
    return d


# ----------------------------------------------------------------- email route
def draft_email(drive: dict, p: Profile) -> dict:
    d = drive["data"]
    system = ("You write short, professional job-application emails for a university student. "
              "Plain text, 90-150 words, polite, no fluff. Use ONLY facts from the profile; never invent "
              "anything. If the drive instructions specify a subject line or format, follow them exactly. "
              'Reply with JSON only: {"subject": "...", "body": "..."}')
    user = (f"Company: {d.get('company')}\nRole: {d.get('role')}\n"
            f"Instructions from the mail: {d.get('apply_instructions') or 'none'}\n"
            f"Documents requested: {d.get('documents') or 'none'}\n"
            f"Student profile: {_profile_facts(p)}\n"
            "Sign off with the student's name, registration number and phone.")
    out = llm.ask_json(system, user, max_tokens=1500)
    subject = out.get("subject") or f"Application for {d.get('role') or 'the position'} - {p.name} ({p.reg_no})"
    return {"to": d["apply_email"], "subject": subject, "body": out.get("body", "").strip()}


def send_email(msg: dict, resume_path: str = ""):
    if not (config.GMAIL_USER and config.GMAIL_APP_PASSWORD):
        raise RuntimeError("GMAIL_USER / GMAIL_APP_PASSWORD not set")
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = config.GMAIL_USER, msg["to"], msg["subject"]
    m.set_content(msg["body"])
    rp = Path(resume_path) if resume_path else None
    if rp and rp.is_file():
        m.add_attachment(rp.read_bytes(), maintype="application", subtype="pdf" if rp.suffix == ".pdf" else "octet-stream",
                         filename=rp.name)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(config.GMAIL_USER, config.GMAIL_APP_PASSWORD.replace(" ", ""))
        s.send_message(m)


# ------------------------------------------------------------------ form route
GET_QUESTIONS_JS = """
() => [...document.querySelectorAll('div[role="listitem"]')].map((el, i) => {
  const h = el.querySelector('div[role="heading"]');
  const raw = h ? h.innerText : '';
  const label = raw.replace(/\\s*\\*\\s*$/, '').trim();
  const required = /\\*\\s*$/.test(raw.trim()) || !!el.querySelector('[aria-label="Required question"]');
  let type = 'unknown', options = [];
  if (el.querySelector('div[role="radiogroup"]')) {
    type = 'radio';
    options = [...el.querySelectorAll('div[role="radio"]')].map(r => r.getAttribute('data-value') || r.getAttribute('aria-label') || '');
  } else if (el.querySelector('div[role="checkbox"]')) {
    type = 'checkbox';
    options = [...el.querySelectorAll('div[role="checkbox"]')].map(r => r.getAttribute('aria-label') || r.getAttribute('data-answer-value') || '');
  } else if (el.querySelector('div[role="listbox"]')) {
    type = 'dropdown';
    options = [...el.querySelectorAll('div[role="option"]')].map(o => (o.getAttribute('data-value') || o.innerText || '').trim()).filter(v => v && v !== 'Choose');
  } else if (el.querySelector('textarea')) { type = 'paragraph'; }
  else if (el.querySelector('input[type="date"]')) { type = 'date'; }
  else if (el.querySelector('input[type="file"]') || /Add file/i.test(el.innerText)) { type = 'file'; }
  else if (el.querySelector('input[type="text"], input[type="email"], input[type="number"], input[type="url"], input[type="tel"]')) { type = 'text'; }
  return {i, label, required, type, options};
}).filter(q => q.label)
"""

TEXT_SEL = ('input[type="text"], input[type="email"], input[type="number"], '
            'input[type="url"], input[type="tel"], textarea')

ERRORS_JS = """
() => [...document.querySelectorAll('[role="alert"]')]
        .filter(e => e.offsetParent !== null && e.innerText.trim())
        .map(e => e.innerText.trim())
"""


def is_form_url(url: str | None) -> bool:
    return bool(url) and ("docs.google.com/forms" in url or "forms.gle" in url)


class FormSession:
    """One Google Form open in a (persistent, logged-in) browser. Steppable: the caller reads the
    questions of the current page, fills them (from the profile or from the user), and moves on."""

    settle_s = 1.5

    def __init__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        kw = dict(headless=True, viewport={"width": 1000, "height": 1500})
        if config.BROWSER_CHANNEL:
            kw["channel"] = config.BROWSER_CHANNEL
        self.ctx = self.pw.chromium.launch_persistent_context(str(config.BROWSER_PROFILE), **kw)
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(8000)
        self.shot, self.shots = None, []

    def close(self):
        for fn in (self.ctx.close, self.pw.stop):
            try:
                fn()
            except Exception:
                pass

    # -------------------------------------------------------------- navigation
    def goto(self, url: str):
        self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        self.settle()

    def settle(self):
        time.sleep(self.settle_s)

    def needs_login(self) -> bool:
        return "accounts.google.com" in self.page.url

    def _button(self, name):
        loc = self.page.get_by_role("button", name=name, exact=True)
        return loc if loc.count() else None

    def has_button(self, name) -> bool:
        return self._button(name) is not None

    def click(self, name) -> bool:
        b = self._button(name)
        if not b:
            return False
        b.first.click()
        self.settle()
        return True

    def validation_errors(self) -> list:
        """Visible 'This is a required question' style messages on the current page."""
        return self.page.evaluate(ERRORS_JS)

    def _snap(self):
        """Screenshot of the page as it is now (after filling), kept for the preview."""
        path = str(config.SHOTS_DIR / f"form-{int(time.time() * 1000)}-p{len(self.shots) + 1}.png")
        self.page.screenshot(path=path, full_page=True)
        self.shots.append(path)
        self.shot = path

    def submit(self) -> bool:
        b = self._button("Submit")
        if not b:
            return False
        b.first.click()
        try:
            self.page.wait_for_selector("text=/response has been recorded|Your response/i", timeout=15000)
            return True
        except Exception:
            return False

    # --------------------------------------------------------------- questions
    def read_questions(self) -> list:
        return self.page.evaluate(GET_QUESTIONS_JS)

    @staticmethod
    def _match(opt_list, val):
        for k, o in enumerate(opt_list):
            if o.strip().lower() == str(val).strip().lower():
                return k
        return None

    def fill_question(self, q: dict, ans) -> bool:
        """Enter `ans` into question `q`. Returns True only if something was really entered."""
        if ans in (None, "", []):
            return False
        el = self.page.locator('div[role="listitem"]').nth(q["i"])   # "i" = index among all listitems
        t, done = q["type"], False
        try:
            if t in ("text", "paragraph", "date"):
                el.locator(TEXT_SEL if t != "date" else 'input[type="date"]').first.fill(str(ans))
                done = True
            elif t == "radio":
                k = self._match(q["options"], ans)
                if k is not None:
                    el.locator('div[role="radio"]').nth(k).click()
                    done = True
            elif t == "checkbox":
                for v in (ans if isinstance(ans, list) else [ans]):
                    k = self._match(q["options"], v)
                    if k is not None:
                        box = el.locator('div[role="checkbox"]').nth(k)
                        if box.get_attribute("aria-checked") != "true":
                            box.click()
                        done = True
            elif t == "dropdown" and self._match(q["options"], ans) is not None:
                el.locator('div[role="listbox"]').first.click()
                el.get_by_role("option", name=str(ans), exact=True).last.click()
                done = True
        except Exception:
            done = False
        return done

    def upload(self, q: dict, path: str) -> bool:
        """Attach a file. Works on plain <input type=file>; Google's own upload picker is best-effort."""
        el = self.page.locator('div[role="listitem"]').nth(q["i"])
        try:
            el.locator('input[type="file"]').first.set_input_files(path)
            return True
        except Exception:
            pass
        try:
            with self.page.expect_file_chooser(timeout=6000) as fc:
                el.get_by_text("Add file").first.click()
            fc.value.set_files(path)
            return True
        except Exception:
            return False

    # -------------------------------------------------------- profile -> answers
    def _answers(self, questions, p: Profile, drive):
        """One model request: map profile facts to these questions (null when not clearly known)."""
        system = ("You fill a job-application form for a student using ONLY the profile given. "
                  "For each question return the answer, or null if the profile does not clearly contain it. "
                  "Never guess. Return null for consent/declaration/signature/captcha/file-upload questions. "
                  "Questions about preferences, expectations, availability or willingness (preferred location, "
                  "expected salary, notice period, relocation) are NOT answered by facts such as where the "
                  "student lives: return null for them. "
                  "For radio and dropdown the answer must be exactly one of the listed options; for checkbox "
                  'a list of listed options. Reply with JSON only: {"answers": {"<index>": answer_or_null}}')
        slim = [{k: q[k] for k in ("i", "label", "type", "options", "required")} for q in questions]
        user = (f"Company: {drive['data'].get('company')}  Role: {drive['data'].get('role')}\n"
                f"Profile: {_profile_facts(p)}\nQuestions: {slim}")
        return llm.ask_json(system, user, max_tokens=3000).get("answers", {})


def prepare(drive: dict, p: Profile) -> Preview:
    """Email / manual routes. (Google Forms are interactive: see formflow.FormFlow.)"""
    d = drive["data"]
    mail = d.get("apply_email")
    if mail:
        msg = draft_email(drive, p)
        text = (f"Draft email to {msg['to']}\nSubject: {msg['subject']}\n"
                f"Attachment: {Path(p.resume_path).name if p.resume_path else 'none'}\n\n{msg['body']}")
        return Preview("email", text, msg)
    return Preview("manual", "This drive has no apply link or email I can use.\n" +
                   (f"Instructions: {d.get('apply_instructions')}" if d.get("apply_instructions") else
                    "Check the app / original mail."))


def execute(prev: Preview, p: Profile) -> tuple[bool, str]:
    """Called only after you confirm. Returns (really_applied, status line)."""
    try:
        if not config.ALLOW_SUBMIT:
            return False, "DRY RUN (PA_ALLOW_SUBMIT=0): approved, but nothing was sent or submitted."
        if prev.kind == "email":
            send_email(prev.payload, p.resume_path)
            return True, f"Email sent to {prev.payload['to']}."
        if prev.kind == "form":
            if prev.session.submit():
                return True, "Form submitted - confirmation page seen."
            return False, "Clicked Submit but did not see the confirmation page. Check the form yourself."
        return False, "Nothing to submit."
    except Exception as e:
        return False, f"Failed: {e}"
    finally:
        if prev.session:
            prev.session.close()


def login_browser():
    """Open a visible browser so you can sign in to your Google account once."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        kw = dict(headless=False)
        if config.BROWSER_CHANNEL:
            kw["channel"] = config.BROWSER_CHANNEL
        ctx = pw.chromium.launch_persistent_context(str(config.BROWSER_PROFILE), **kw)
        page = ctx.new_page()
        page.goto("https://accounts.google.com/")
        input("Sign in to your @vitstudent.ac.in Google account in the browser, then press Enter here...")
        ctx.close()
