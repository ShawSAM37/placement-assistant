"""Interactive Google-Form filling.

The profile (and answers you gave before) fill what they can. For anything left, the flow asks YOU,
one question at a time, then types your answer into the form, and finally hands back a preview.
It never submits: that is a separate, explicit approval in the bot.

It is a state machine the bot drives:
    flow.start()            -> Result      (first question, or the final preview)
    flow.on_text("...")     -> Result|None (the user typed an answer)
    flow.on_button("o2")    -> Result|None (the user tapped a button)
A Result is one of:  prompt | edit (re-draw the buttons in place) | final | blocked | error
"""
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config, db, llm
from .apply import FormSession, _profile_facts
from .eligibility import Profile

SENSITIVE_RE = re.compile(r"aadhaar|aadhar|\bpan\b|passport|password|\botp\b|\bcvv\b|bank account|account number|"
                          r"\bifsc\b|\bssn\b|voter|driving licen", re.I)
CONSENT_RE = re.compile(r"\b(declare|declaration|i agree|agree to|consent|undertaking|hereby|certify|"
                        r"terms and conditions|placement policy)\b", re.I)
RESUME_RE = re.compile(r"resume|\bcv\b|curriculum vitae", re.I)
AGREE_RE = re.compile(r"agree|accept|\byes\b|confirm|declare|certif", re.I)
YES_RE = re.compile(r"^(y|yes|yeah|yep|ok|okay|sure|tick|agree)\b", re.I)
NO_RE = re.compile(r"^(n|no|nope|nah|leave|skip)\b", re.I)

# Questions about preferences / expectations are never answered from profile facts (where you live is not
# where you want to work). They are always asked, then remembered.
PREFERENCE_RE = re.compile(r"prefer|expected|expectation|willing|relocat|notice period|salary|\bctc\b|\blpa\b|"
                           r"available from|joining date", re.I)
REMEMBERABLE = ("choice", "multi", "text", "date")      # never remembered: paragraphs, consents, sensitive, files
LOGIN_MSG = "Google login needed. Run:  python -m pa login-browser   (once), then try again."

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%b %d, %Y")


@dataclass
class Result:
    kind: str                       # prompt | edit | final | blocked | error
    text: str = ""
    buttons: list | None = None
    wants_text: bool = False
    sensitive: bool = False         # the user's next text reply holds a sensitive value: delete it afterwards


def parse_date(text) -> str | None:
    t = re.sub(r"\s+", " ", str(text or "").strip())
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(t, f).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def classify(q: dict) -> str:
    label, t = q["label"], q["type"]
    if SENSITIVE_RE.search(label):
        return "sensitive"
    if t == "file":
        return "resume" if RESUME_RE.search(label) else "file"
    if t == "checkbox" and CONSENT_RE.search(label) and any(AGREE_RE.search(o) for o in q["options"]):
        return "consent"
    return {"radio": "choice", "dropdown": "choice", "checkbox": "multi", "text": "text",
            "paragraph": "paragraph", "date": "date"}.get(t, "unknown")


def _fmt(v) -> str:
    s = ", ".join(v) if isinstance(v, list) else str(v)
    return s if len(s) <= 80 else s[:77] + "..."


class FormFlow:
    def __init__(self, session: FormSession, profile: Profile, drive: dict, flow_id: int, url: str,
                 test: bool = False, ask_sensitive: bool | None = None):
        self.s, self.p, self.drive, self.id, self.url, self.test = session, profile, drive, flow_id, url, test
        self.ask_sensitive = config.ASK_SENSITIVE if ask_sensitive is None else ask_sensitive
        self.filled: list = []        # (label, value, source)   source: profile | remembered | you | drafted
        self.blank: list = []         # (label, kind, required)  left for the user to do by hand
        self.queue: list = []         # required questions still to ask on this page
        self.optional: list = []      # optional blanks on this page (asked only if the user wants)
        self.gate_done = False
        self.page_qs: list = []
        self.page_no = 0
        self.current: dict | None = None
        self.selected: list = []
        self.draft: str | None = None
        self.note = ""
        self.seq = 0                  # bumped for every new prompt: stale buttons are ignored
        self.drive_id = None
        self.last = time.time()
        self.finished = False

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> Result:
        try:
            self.s.goto(self.url)
            if self.s.needs_login():
                return self._end("error", LOGIN_MSG)
            self._load_page()
            return self.advance()
        except Exception as e:
            return self._fail(e)

    def close(self):
        self.finished = True
        self.s.close()

    def _end(self, kind, text) -> Result:
        self.finished = True
        return Result(kind, text)

    def _fail(self, e) -> Result:
        if isinstance(e, llm.RateLimited):
            return self._end("error", f"All the free LLM providers are rate-limited right now "
                                      f"(retry after {e.reset_utc} UTC). Tap Apply again later.")
        return self._end("error", f"The form run failed: {e}")

    # -------------------------------------------------------------- page loading
    def _valid(self, q, v):
        """Coerce a stored / model-suggested value to something this question accepts, else None."""
        if v in (None, "", []):
            return None
        k = q["kind"]
        if k == "choice":
            i = self.s._match(q["options"], v)
            return q["options"][i] if i is not None else None
        if k == "multi":
            out = []
            for x in (v if isinstance(v, list) else [v]):
                i = self.s._match(q["options"], x)
                if i is not None:
                    out.append(q["options"][i])
            return out or None
        if k == "date":
            return parse_date(v)
        return str(v).strip() or None

    def _load_page(self):
        self.page_no += 1
        qs = self.s.read_questions()
        for q in qs:
            q["kind"] = classify(q)
        self.page_qs = qs
        self.queue, self.optional, self.gate_done = [], [], False

        auto = {}                                              # question index -> (value, source)
        for q in qs:                                           # 1) answers you gave on earlier forms
            if q["kind"] in REMEMBERABLE:
                v = self._valid(q, db.answer_get(q["label"]))
                if v is not None:
                    auto[q["i"]] = (v, "remembered")
        cand = [q for q in qs if q["kind"] in ("choice", "multi", "text", "date", "paragraph")
                and q["i"] not in auto and not PREFERENCE_RE.search(q["label"])]
        if cand:                                               # 2) the profile (one model request per page)
            answers = self.s._answers(cand, self.p, self.drive)
            for q in cand:
                v = self._valid(q, answers.get(str(q["i"])))
                if v is not None:
                    auto[q["i"]] = (v, "profile")

        done = set()
        for q in qs:
            if q["i"] in auto and self.s.fill_question(q, auto[q["i"]][0]):
                self.filled.append((q["label"], auto[q["i"]][0], auto[q["i"]][1]))
                done.add(q["i"])
        for q in qs:                                           # 3) whatever is left
            if q["i"] in done:
                continue
            k = q["kind"]
            if k == "resume" and self.p.resume_path and Path(self.p.resume_path).is_file():
                if self.s.upload(q, self.p.resume_path):
                    self.filled.append((q["label"], Path(self.p.resume_path).name, "profile"))
                else:
                    self.blank.append((q["label"], "upload failed", q["required"]))
            elif k in ("resume", "file", "unknown") or (k == "sensitive" and not self.ask_sensitive):
                self.blank.append((q["label"], "sensitive" if k == "sensitive" else k, q["required"]))
            else:
                (self.queue if q["required"] else self.optional).append(q)

    # ------------------------------------------------------------------ advancing
    def advance(self) -> Result:
        """Run until the user has to answer something, or the form is ready / stuck."""
        self.last = time.time()
        try:
            while True:
                if self.current is None and self.queue:
                    self.current, self.selected, self.draft, self.note = self.queue.pop(0), [], None, ""
                if self.current is not None:
                    return self._prompt()
                if self.optional and not self.gate_done:
                    return self._gate()
                self.s._snap()                                  # this page, as filled
                if self.s.has_button("Submit"):
                    return Result("final", self.summary())
                if not self.s.has_button("Next"):
                    return self._end("error", "Could not find a Next/Submit button. Open the form yourself: "
                                              + self.url)
                before = [q["label"] for q in self.page_qs]
                self.s.click("Next")
                errors = self.s.validation_errors()
                if errors:
                    return self._stuck(errors)
                self._load_page()
                if [q["label"] for q in self.page_qs] == before:
                    return self._stuck([])
        except Exception as e:
            return self._fail(e)

    def _stuck(self, errors) -> Result:
        req = [label for label, _, required in self.blank if required]
        msg = f"The form will not go past page {self.page_no}"
        msg += f" ({errors[0]})." if errors else "."
        if req:
            msg += "\nStill blank (required): " + ", ".join(req)
        return self._end("blocked", msg + "\nFinish it yourself: " + self.url)

    @property
    def blocked(self) -> bool:
        return any(required for _, _, required in self.blank)

    def summary(self) -> str:
        d = self.drive["data"]
        lines = [f"Form filled for {d.get('company')} - {d.get('role')}. NOT submitted yet.", "",
                 f"Filled ({len(self.filled)}):"]
        tag = {"profile": "profile", "remembered": "remembered", "you": "you", "drafted": "drafted by AI"}
        lines += [f"  ✓ {label}: {_fmt(v)}  [{tag.get(src, src)}]" for label, v, src in self.filled] \
            or ["  (nothing could be filled)"]
        if self.blank:
            lines += ["", "Left blank:"] + [f"  ✗ {label}  [{'required' if req else 'optional'}, {why}]"
                                           for label, why, req in self.blank]
        if self.blocked:
            lines.append("\nRequired questions are blank, so the form would reject a submit. "
                         "Finish it yourself: " + self.url)
        return "\n".join(lines)

    # -------------------------------------------------------------------- prompts
    def _rows(self, labels_codes, per_row=2):
        return [labels_codes[i:i + per_row] for i in range(0, len(labels_codes), per_row)]

    def _prompt(self) -> Result:
        self.seq += 1
        q, k = self.current, self.current["kind"]
        head = f"❓ {q['label']}  ({'required' if q['required'] else 'optional'})"
        if self.note:
            head += f"\n⚠️ {self.note}"
        tail = [[("Skip", "sk"), ("I'll fill it myself", "ys")]]
        if k == "choice":
            opts = [(o[:30], f"o{i}") for i, o in enumerate(q["options"])]
            return Result("prompt", head, self._rows(opts) + tail)
        if k == "multi":
            opts = [(("☑ " if o in self.selected else "☐ ") + o[:28], f"t{i}") for i, o in enumerate(q["options"])]
            return Result("prompt", head + "\nTap all that apply, then Done.",
                          self._rows(opts) + [[("Done", "dn"), ("Skip", "sk")]])
        if k == "consent":
            return Result("prompt", f"☑️ The form asks you to confirm:\n“{q['label']}”\nTick it?",
                          [[("✅ Yes, tick it", "yy"), ("No, leave it", "nn")]])
        if k == "paragraph" and self.draft:
            return Result("prompt", f"✍️ {q['label']}\n\nDraft:\n{self.draft}\n\nTap Use, or just reply with your own text.",
                          [[("✅ Use this", "us"), ("🔁 Redo", "dr")], [("Skip", "sk")]], wants_text=True)
        hint = {"date": "\nReply with a date, e.g. 15-08-2004.",
                "sensitive": "\n🔒 Sensitive. Telegram keeps chat history: I will delete your reply right after "
                             "filling it in, and it is never sent to an AI model. Or tap “I'll fill it myself”.",
                "paragraph": "\nReply with your answer, or let me draft it from your profile."}.get(k, "\nReply with your answer.")
        buttons = ([[("✍️ Draft it for me", "dr")]] if k == "paragraph" else []) + tail
        return Result("prompt", head + hint, buttons, wants_text=True, sensitive=(k == "sensitive"))

    def _gate(self) -> Result:
        self.seq += 1
        names = "\n".join(f" - {q['label']}" for q in self.optional)
        return Result("prompt", f"{len(self.optional)} optional question(s) are still blank:\n{names}\nAnswer them?",
                      [[("Answer them", "ao"), ("Skip them", "so")]])

    # --------------------------------------------------------------- user answers
    def _provide(self, value, source="you") -> Result:
        q = self.current
        if not self.s.fill_question(q, value):
            self.note = "I couldn't enter that into the form. Try again, or Skip."
            return self._prompt()
        shown = "(hidden)" if q["kind"] == "sensitive" else value
        self.filled.append((q["label"], shown, source))
        if source == "you" and q["kind"] in REMEMBERABLE:
            db.answer_set(q["label"], value)
        self.current = None
        return self.advance()

    def on_text(self, text: str) -> Result | None:
        if self.finished or self.current is None:
            return None
        self.last = time.time()
        q, k, t = self.current, self.current["kind"], (text or "").strip()
        if not t:
            return None
        if k in ("text", "paragraph", "sensitive"):
            return self._provide(t)
        if k == "date":
            d = parse_date(t)
            if not d:
                self.note = "I couldn't read that date. Try 15-08-2004."
                return self._prompt()
            return self._provide(d)
        if k == "choice":
            i = self.s._match(q["options"], t)
            if i is None:
                self.note = "Please tap one of the buttons."
                return self._prompt()
            return self._provide(q["options"][i])
        if k == "consent":
            return self.on_button("yy" if YES_RE.match(t) else "nn" if NO_RE.match(t) else "?")
        self.note = "Please use the buttons."
        return self._prompt()

    def on_button(self, code: str) -> Result | None:
        if self.finished:
            return None
        self.last = time.time()
        if code == "ys":
            return self._end("blocked", "OK. Finish it yourself: " + self.url)
        if code in ("ao", "so"):
            if code == "ao":
                self.queue, self.optional = self.optional, []
            else:
                self.blank += [(q["label"], q["kind"], False) for q in self.optional]
                self.optional = []
            self.gate_done = True
            return self.advance()
        q = self.current
        if q is None:
            return None
        k = q["kind"]
        if code == "sk":
            self.blank.append((q["label"], k, q["required"]))
            self.current = None
            return self.advance()
        if code[0] == "o" and k == "choice" and code[1:].isdigit() and int(code[1:]) < len(q["options"]):
            return self._provide(q["options"][int(code[1:])])
        if code[0] == "t" and k == "multi" and code[1:].isdigit() and int(code[1:]) < len(q["options"]):
            o = q["options"][int(code[1:])]
            self.selected = [x for x in self.selected if x != o] if o in self.selected else self.selected + [o]
            seq = self.seq
            r = self._prompt()
            self.seq = seq                       # same message, same question: its buttons stay valid
            r.kind = "edit"                      # redraw that message's buttons instead of sending a new one
            return r
        if code == "dn" and k == "multi":
            if not self.selected:
                self.note = "Pick at least one, or Skip."
                return self._prompt()
            return self._provide([o for o in q["options"] if o in self.selected])
        if k == "consent" and code in ("yy", "nn"):
            if code == "nn":
                self.blank.append((q["label"], "you declined", q["required"]))
                self.current = None
                return self.advance()
            opt = next((o for o in q["options"] if AGREE_RE.search(o)), q["options"][0])
            return self._provide([opt])
        if k == "paragraph" and code in ("dr", "us"):
            if code == "us" and self.draft:
                return self._provide(self.draft, "drafted")
            return self._make_draft()
        return None

    def _make_draft(self) -> Result:
        q = self.current
        d = self.drive["data"]
        system = ("You write a short answer (60-90 words) to one job-application question for a university "
                  "student. First person, honest and specific. Use ONLY facts from the profile; never invent "
                  "anything. No greeting or sign-off. Plain text.")
        user = (f"Company: {d.get('company')}\nRole: {d.get('role')}\nQuestion: {q['label']}\n"
                f"Profile: {_profile_facts(self.p)}")
        try:
            self.draft = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                  max_tokens=1200).strip().strip('"')
            self.note = ""
        except llm.RateLimited:
            self.draft, self.note = None, "The free AI providers are rate-limited right now. Write it yourself or Skip."
        return self._prompt()
