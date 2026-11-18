"""Interactive Google-Form filling (pa/formflow.py) and its Telegram wiring (pa/bot.py).

Real browser (Playwright) on the built-in demo form; the model is replaced by fixed answers, Telegram by
a fake. Nothing touches the network."""
import os

import pytest

from pa import apply, bot, config, db, formflow, llm
from pa.bot import DEMO_FORM, TEST_ID
from pa.eligibility import Profile

pytest.importorskip("playwright.sync_api")

PROFILE_ANSWERS = {                      # what a (well-behaved) model returns for the demo form
    "Full Name": "Test Student", "Registration Number": "23ABC0001", "VIT Email": "test.student@example.com",
    "Mobile": "9000000000", "Date of Birth": "2004-08-15", "Gender": "Male", "Branch": "CSE",
    "Current CGPA": "7.5", "10th": "93", "12th": "88", "backlogs": "No", "Technical skills": ["Python", "SQL"],
    "LinkedIn": "https://linkedin.com/in/x", "GitHub": "https://github.com/x",
    # traps: the model "helpfully" answers preference questions. The flow must ignore these.
    "Preferred work location": ["Hyderabad"], "Expected CTC": "10",
}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "BROWSER_PROFILE", tmp_path / "browser")
    monkeypatch.setattr(config, "SHOTS_DIR", tmp_path)
    monkeypatch.setattr(config, "ALLOW_SUBMIT", False)
    monkeypatch.setattr(apply.FormSession, "settle_s", 0.1)
    omit = []

    def fake_answers(self, questions, p, drive):
        return {str(q["i"]): v for q in questions for k, v in PROFILE_ANSWERS.items()
                if k.lower() in q["label"].lower() and not any(o.lower() in q["label"].lower() for o in omit)}
    monkeypatch.setattr(apply.FormSession, "_answers", fake_answers)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "I like building reliable AI systems and want to contribute.")
    return omit


@pytest.fixture
def make_flow(tmp_path):
    flows = []

    def make(url=None, ask_sensitive=False, resume=None, **kw):
        s = apply.FormSession()
        me = Profile(name="Test Student", reg_no="23ABC0001", resume_path=str(resume or ""), raw={"name": "Test"})
        f = formflow.FormFlow(s, me, {"data": {"company": "Acme", "role": "SDE"}}, 1, url or DEMO_FORM.as_uri(),
                              test=True, ask_sensitive=ask_sensitive)
        flows.append(f)
        return f
    yield make
    for f in flows:
        f.close()


def labels(res):
    return [l for row in (res.buttons or []) for l, _ in row]


def codes(res):
    return [c for row in (res.buttons or []) for _, c in row]


def value_of(flow, index, selector="input"):
    return flow.s.page.locator('div[role="listitem"]').nth(index).locator(selector).first.input_value()


def to_final(flow, res):
    """Answer every prompt in the cheapest way (decline optional, say No / tick consent)."""
    for _ in range(30):
        if res.kind == "final":
            return res
        if res.kind != "prompt":
            raise AssertionError(f"unexpected {res.kind}: {res.text}")
        c = codes(res)
        res = flow.on_button("so" if "so" in c else "yy" if "yy" in c else "o1" if "o1" in c else "sk")
    raise AssertionError("did not reach the final page")


# ------------------------------------------------------------ profile + questions
def test_profile_fills_page_one_then_asks_required_questions_in_order(make_flow):
    f = make_flow()
    res = f.start()
    assert res.kind == "prompt" and "job offer" in res.text and "required" in res.text
    assert labels(res)[:2] == ["Yes", "No"] and "sk" in codes(res) and "ys" in codes(res)
    assert f.page_no == 2                       # page 1 was complete, so it moved on by itself
    res = f.on_button("o1")                      # No
    assert res.kind == "prompt" and "declare" in res.text and codes(res)[:2] == ["yy", "nn"]


def test_preference_questions_are_asked_even_if_the_model_answers_them(make_flow):
    f = make_flow()
    f.start()
    res = f.on_button("o1")
    res = f.on_button("yy")
    assert res.kind == "prompt" and "optional question(s)" in res.text
    assert "Preferred work location" in res.text and "Expected CTC" in res.text
    assert not any("Hyderabad" in str(v) or v == "10" for _, v, _ in f.filled)   # the model's guesses were dropped


def test_answers_are_remembered_and_reused_on_the_next_form(make_flow):
    f = make_flow()
    res = f.start()
    f.on_button("o1")
    assert db.answer_get("Do you currently hold a job offer from another company?") == "No"
    f.close()
    f2 = make_flow()
    res2 = f2.start()                            # the job-offer question is not asked again
    assert res2.kind == "prompt" and "declare" in res2.text
    assert ("Do you currently hold a job offer from another company?", "No", "remembered") in f2.filled


def test_consent_is_never_ticked_without_a_yes(make_flow):
    f = make_flow()
    f.start()
    res = f.on_button("o1")
    res = f.on_button("nn")                      # decline the declaration
    assert not any("declare" in l for l, _, _ in f.filled)
    res = f.on_button("so")
    assert res.kind == "final" and f.blocked
    assert any("declare" in l for l, why, req in f.blank)


def test_sensitive_question_is_left_for_the_user_by_default(make_flow):
    f = make_flow()
    res = to_final(f, f.start())
    assert "Aadhaar number" in res.text and "sensitive" in res.text and f.blocked
    assert not any("Aadhaar" in a["label"] for a in db.answers_list())


def test_sensitive_question_when_enabled_is_hidden_and_never_remembered(make_flow, tmp_path):
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF-1.4 demo")
    f = make_flow(ask_sensitive=True, resume=pdf)
    res = f.start()
    assert "Aadhaar" in res.text and res.sensitive and res.wants_text and "never sent to an AI" in res.text
    res = f.on_text("1234 5678 9012")            # obviously fake demo value
    assert value_of(f, 4) == "1234 5678 9012"    # really typed into the form
    res = to_final(f, res)
    assert "Aadhaar number: (hidden)" in res.text and "1234" not in res.text
    assert not f.blocked
    assert not any("aadhaar" in a["label"].lower() for a in db.answers_list())


def test_resume_is_uploaded_from_the_profile(make_flow, tmp_path):
    pdf = tmp_path / "my_resume.pdf"
    pdf.write_bytes(b"%PDF-1.4 demo")
    f = make_flow(resume=pdf)
    res = to_final(f, f.start())
    assert value_of(f, 8, 'input[type="file"]').endswith("my_resume.pdf")
    assert "Upload your resume (PDF): my_resume.pdf  [profile]" in res.text


def test_missing_resume_file_is_reported_and_blocks(make_flow):
    f = make_flow()                              # profile has no resume path
    res = to_final(f, f.start())
    assert "Upload your resume (PDF)" in res.text and "required" in res.text and f.blocked


# ------------------------------------------------------------------- typed replies
def test_text_and_date_replies_and_bad_input(make_flow, env, monkeypatch):
    env += ["Date of Birth", "Gender"]           # the model could not answer these
    before_next = []
    real_click = apply.FormSession.click

    def spy(self, name):                         # page 1 disappears on Next, so look at it first
        if name == "Next" and not before_next:
            before_next.append(self.page.locator('div[role="listitem"]').nth(5)
                               .locator('div[role="radio"][aria-checked="true"]').get_attribute("data-value"))
        return real_click(self, name)
    monkeypatch.setattr(apply.FormSession, "click", spy)
    f = make_flow()
    res = f.start()
    assert "Date of Birth" in res.text and res.wants_text and "15-08-2004" in res.text
    res = f.on_text("garbage")
    assert "couldn't read that date" in res.text
    res = f.on_text("15/08/2004")
    assert value_of(f, 4, 'input[type="date"]') == "2004-08-15"
    assert "Gender" in res.text and "Male" in labels(res)
    res = f.on_text("banana")
    assert "tap one of the buttons" in res.text
    res = f.on_text("male")                      # typed instead of tapped
    assert before_next == ["Male"]               # really selected in the form before it moved on
    assert ("Gender", "Male", "you") in f.filled
    assert db.answer_get("Gender") == "Male"


def test_multi_select_toggles_in_place_and_needs_a_selection(make_flow):
    f = make_flow()
    f.start(); f.on_button("o1"); f.on_button("yy")
    res = f.on_button("ao")
    assert "Preferred work location" in res.text and labels(res)[0] == "☐ Bengaluru"
    seq = f.seq
    res = f.on_button("t0")
    assert res.kind == "edit" and labels(res)[0] == "☑ Bengaluru" and f.seq == seq   # same message, same question
    res = f.on_button("t0")
    assert labels(res)[0] == "☐ Bengaluru"
    res = f.on_button("dn")
    assert res.kind == "prompt" and "Pick at least one" in res.text
    f.on_button("t3"); f.on_button("t0")
    res = f.on_button("dn")
    assert ("Preferred work location(s)", ["Bengaluru", "Pune"], "you") in f.filled
    assert db.answer_get("Preferred work location(s)") == ["Bengaluru", "Pune"]


def test_skip_a_required_question_blocks_the_submit(make_flow):
    f = make_flow()
    f.start()
    res = f.on_button("sk")                      # skip the job-offer question
    res = f.on_button("yy")
    res = f.on_button("so")
    assert res.kind == "final" and f.blocked and "job offer" in res.text and "required" in res.text


def test_fill_it_myself_ends_with_the_link(make_flow):
    f = make_flow()
    f.start()
    res = f.on_button("ys")
    assert res.kind == "blocked" and DEMO_FORM.name in res.text and f.finished
    assert f.on_button("o1") is None and f.on_text("x") is None   # nothing works on a finished flow


def test_optional_blanks_can_be_declined_or_answered(make_flow):
    f = make_flow()
    f.start(); f.on_button("o1")
    res = f.on_button("yy")
    assert "optional question(s)" in res.text and codes(res) == ["ao", "so"]
    res = f.on_button("so")
    assert res.kind == "final" and any(l.startswith("Expected CTC") and not req for l, _, req in f.blank)


def test_ai_draft_for_a_paragraph_question(make_flow, monkeypatch):
    f = make_flow()
    f.start(); f.on_button("o1"); f.on_button("yy"); f.on_button("ao")
    f.on_button("sk")                            # location
    res = f.on_button("sk")                      # CTC
    assert "Why do you want to join" in res.text and "dr" in codes(res)
    res = f.on_button("dr")
    assert "reliable AI systems" in res.text and codes(res)[:2] == ["us", "dr"]
    res = f.on_button("us")
    assert value_of(f, 7, "textarea") == "I like building reliable AI systems and want to contribute."
    assert res.kind == "final"
    assert ("Why do you want to join Acme Technologies?", "I like building reliable AI systems and want to "
            "contribute.", "drafted") in f.filled
    assert db.answer_get("Why do you want to join Acme Technologies?") is None   # paragraphs are not remembered
    assert "drafted by AI" in res.text


def test_ai_draft_rate_limited_falls_back_to_the_user(make_flow, monkeypatch):
    def limited(*a, **k):
        raise llm.RateLimited("2026-11-19 00:00")
    monkeypatch.setattr(llm, "chat", limited)
    f = make_flow()
    f.start(); f.on_button("o1"); f.on_button("yy"); f.on_button("ao"); f.on_button("sk"); f.on_button("sk")
    res = f.on_button("dr")
    assert res.kind == "prompt" and "rate-limited" in res.text and f.draft is None
    res = f.on_text("I like the product.")       # typing your own answer still works
    assert res.kind == "final"


# ------------------------------------------------------------ errors and validation
def test_login_wall_is_reported(make_flow, monkeypatch):
    monkeypatch.setattr(apply.FormSession, "needs_login", lambda self: True)
    res = make_flow().start()
    assert res.kind == "error" and "login-browser" in res.text


def test_all_providers_limited_is_reported_not_crashed(make_flow, monkeypatch):
    def limited(self, qs, p, d):
        raise llm.RateLimited("2026-11-19 00:00")
    monkeypatch.setattr(apply.FormSession, "_answers", limited)
    res = make_flow().start()
    assert res.kind == "error" and "rate-limited" in res.text


def test_required_blank_that_the_form_rejects_is_reported(make_flow, tmp_path):
    page = tmp_path / "stuck.html"
    page.write_text("""<body><div id=r></div><script>
      const q=(l,b)=>`<div role="listitem"><div role="heading">${l} *</div>${b}</div>`;
      r.innerHTML=q("Aadhaar number","<input type=text>")+
       `<div role=button tabindex=0 onclick="if(!document.querySelector('input').value){
          document.querySelector('[role=listitem]').insertAdjacentHTML('beforeend',
          '<div role=alert>This is a required question</div>')}else{r.innerHTML='<p>page2</p>'}">Next</div>`;
    </script></body>""", encoding="utf-8")
    res = make_flow(url=page.as_uri()).start()
    assert res.kind == "blocked" and "required question" in res.text and "Aadhaar number" in res.text


# ------------------------------------------------------------------- Telegram side
class FakeTG:
    chat_id = "42"

    def __init__(self):
        self.sent, self.photos, self.deleted, self.edits, self.cleared, self.answers = [], [], [], [], [], []

    def send(self, text, buttons=None):
        self.sent.append((text, buttons))
        return {"chat": {"id": 42}, "message_id": len(self.sent)}

    def send_photo(self, path, caption=""):
        assert os.path.getsize(path) > 5000
        self.photos.append((path, caption))

    def answer(self, cb_id, text=""): self.answers.append(text)
    def clear_buttons(self, message): self.cleared.append(message["message_id"])
    def edit_buttons(self, message, buttons): self.edits.append((message["message_id"], buttons))
    def delete_message(self, message): self.deleted.append(message["message_id"]); return True


@pytest.fixture
def tbot(monkeypatch, tmp_path):
    monkeypatch.setattr(apply.FormSession, "settle_s", 0.1)
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF-1.4 demo")
    b = bot.Bot.__new__(bot.Bot)
    b.tg, b.previews, b.last_error = FakeTG(), {}, None
    b.profile = Profile(name="Test Student", reg_no="23ABC0001", resume_path=str(pdf), raw={"name": "Test"})
    yield b
    if b.flow:
        b.flow.close()
    for k in list(b.previews):
        b._drop_preview(k)


def tap(b, label):
    text, buttons = b.tg.sent[-1]
    data = next(d for row in buttons for l, d in row if label in l)
    b.on_callback({"id": "1", "data": data, "message": {"chat": {"id": 42}, "message_id": len(b.tg.sent)}})


def say(b, text, mid=900):
    b.on_message({"text": text, "message_id": mid, "chat": {"id": 42}})


def test_formtest_end_to_end_in_telegram(tbot):
    b = tbot
    say(b, "/formtest")
    assert "Form test on the demo form" in b.tg.sent[0][0]
    assert "job offer" in b.tg.sent[-1][0]                        # first question, with buttons
    tap(b, "No")
    assert "declare" in b.tg.sent[-1][0]
    tap(b, "Yes, tick")
    tap(b, "Skip them")
    assert len(b.tg.photos) == 2                                  # one screenshot per form page
    text, buttons = b.tg.sent[-1]
    assert "NOT submitted yet" in text and "Aadhaar number" in text
    assert any("Submit form (test: sends nothing)" in l for row in buttons for l, _ in row)
    tap(b, "Submit form")
    assert "nothing was submitted" in b.tg.sent[-1][0] and b.flow is None and TEST_ID not in b.previews


def test_stale_buttons_cannot_answer_the_wrong_question(tbot):
    b = tbot
    say(b, "/formtest")
    old = b.tg.sent[-1][1]                                        # buttons of the job-offer question
    tap(b, "No")                                                  # now the declaration is current
    stale = next(d for row in old for l, d in row if l == "Yes")
    b.on_callback({"id": "9", "data": stale, "message": {"chat": {"id": 42}, "message_id": 2}})
    assert b.tg.answers[-1] == "That question is no longer active."
    assert "declare" in b.tg.sent[-1][0] and b.flow.current["label"].startswith("I declare")   # nothing changed


def test_typed_replies_go_to_the_question_not_the_announcement_parser(tbot, monkeypatch):
    b = tbot
    monkeypatch.setattr(config, "ASK_SENSITIVE", True)
    called = []
    monkeypatch.setattr(b, "scan_async", lambda *a, **k: called.append(1), raising=False)
    monkeypatch.setattr(bot.pipeline, "add_pasted", lambda *a, **k: called.append(2))
    say(b, "/formtest")
    assert "Aadhaar" in b.tg.sent[-1][0]
    say(b, "1111 2222 3333", mid=901)
    assert called == [] and 901 in b.tg.deleted                    # consumed as the answer, then deleted
    assert "job offer" in b.tg.sent[-1][0]
    assert "1111" not in " ".join(t for t, _ in b.tg.sent)         # never echoed back


def test_non_sensitive_reply_is_not_deleted(tbot, env):
    b = tbot
    env += ["Date of Birth"]
    say(b, "/formtest")
    say(b, "15-08-2004", mid=902)
    assert 902 not in b.tg.deleted


def test_multi_select_edits_buttons_in_place(tbot):
    b = tbot
    say(b, "/formtest")
    tap(b, "No"); tap(b, "Yes, tick"); tap(b, "Answer them")
    n = len(b.tg.sent)
    tap(b, "Bengaluru")
    assert len(b.tg.sent) == n and b.tg.edits                      # edited, not a new message
    assert any("☑ Bengaluru" in l for row in b.tg.edits[-1][1] for l, _ in row)


def test_cancel_closes_the_form(tbot):
    b = tbot
    say(b, "/formtest")
    assert b.flow
    session = b.flow.s
    say(b, "/cancel")
    assert b.flow is None and "Cancelled" in b.tg.sent[-1][0]
    with pytest.raises(Exception):
        session.page.title()
    say(b, "/cancel")
    assert "Nothing to cancel" in b.tg.sent[-1][0]


def test_second_form_while_one_is_open_is_refused(tbot):
    b = tbot
    say(b, "/formtest")
    say(b, "/formtest")
    assert "middle of another form" in b.tg.sent[-1][0]


def test_answers_and_forget_commands(tbot):
    b = tbot
    db.answer_set("Gender", "Male")
    db.answer_set("Expected CTC (LPA)", "12")
    say(b, "/answers")
    assert "1. " in b.tg.sent[-1][0] and "Male" in b.tg.sent[-1][0]
    say(b, "/forget 1")
    assert len(db.answers_list()) == 1
    say(b, "/forget all")
    assert db.answers_list() == [] and "Forgot 1" in b.tg.sent[-1][0]
    say(b, "/answers")
    assert "don't remember" in b.tg.sent[-1][0]


def _real_drive(monkeypatch):
    """A stored drive whose apply link is the demo form (is_form_url is told it is a Google form)."""
    monkeypatch.setattr(apply, "is_form_url", lambda url: True)
    d = {"company": "Acme", "role": "SDE", "apply_url": DEMO_FORM.as_uri(), "deadline": "2099-01-01"}
    drive_id, _ = db.save_drive("m1", d, "ELIGIBLE", [])
    return drive_id


def test_real_drive_dry_run_never_submits(tbot, monkeypatch):
    b = tbot
    monkeypatch.setattr(config, "ASK_SENSITIVE", True)
    did = _real_drive(monkeypatch)
    b.on_callback({"id": "1", "data": f"ap:{did}", "message": {"chat": {"id": 42}, "message_id": 1}})
    say(b, "999900001111", mid=950)                              # Aadhaar (demo value)
    tap(b, "No"); tap(b, "Yes, tick"); tap(b, "Skip them")
    text, buttons = b.tg.sent[-1]
    assert "Final approval?" in text and any("✅ Submit form" == l for row in buttons for l, _ in row)
    tap(b, "Submit form")
    assert "DRY RUN" in b.tg.sent[-1][0] and db.get_drive(did)["status"] != "applied"


def test_real_drive_live_submits_after_the_final_tap(tbot, monkeypatch):
    b = tbot
    monkeypatch.setattr(config, "ASK_SENSITIVE", True)
    monkeypatch.setattr(config, "ALLOW_SUBMIT", True)
    did = _real_drive(monkeypatch)
    b.on_callback({"id": "1", "data": f"ap:{did}", "message": {"chat": {"id": 42}, "message_id": 1}})
    say(b, "999900001111", mid=950)
    tap(b, "No"); tap(b, "Yes, tick"); tap(b, "Skip them")
    assert db.get_drive(did)["status"] != "applied"              # nothing sent until the last tap
    tap(b, "Submit form")
    assert "Form submitted" in b.tg.sent[-1][0] and db.get_drive(did)["status"] == "applied"


def test_real_drive_with_blank_required_questions_cannot_be_submitted(tbot, monkeypatch):
    b = tbot
    monkeypatch.setattr(config, "ASK_SENSITIVE", False)          # Aadhaar stays blank
    monkeypatch.setattr(config, "ALLOW_SUBMIT", True)
    did = _real_drive(monkeypatch)
    b.on_callback({"id": "1", "data": f"ap:{did}", "message": {"chat": {"id": 42}, "message_id": 1}})
    tap(b, "No"); tap(b, "Yes, tick"); tap(b, "Skip them")
    text, buttons = b.tg.sent[-1]
    assert [l for row in buttons for l, _ in row] == ["Close"]   # no submit button at all
    assert "Aadhaar number" in text


def test_catch_up_announces_what_a_stopped_bot_never_sent(tbot):
    b = tbot
    did, _ = db.save_drive("m1", {"company": "Acme", "role": "SDE", "deadline": "2099-01-01"}, "ELIGIBLE", [])
    eid = db.add_event("m2", "Acme", "test", "2099-01-01 10:00", "Acme: test", "k1", mine=True)
    old = db.add_event("m3", "Old", "test", "2020-01-01 10:00", "Old: test", "k2")
    b.catchup()
    texts = " ".join(t for t, _ in b.tg.sent)
    assert "Acme" in texts and "YOU ARE SHORTLISTED" in texts and "Old" not in texts
    assert db.unannounced_events() == [] and db.get_drive(did)["status"] == "notified"
    n = len(b.tg.sent)
    b.catchup()
    assert len(b.tg.sent) == n                                   # nothing is announced twice


def test_scan_runs_in_the_background_and_not_twice(tbot, monkeypatch):
    import threading
    b = tbot
    b._scan_lock = threading.Lock()
    release, started = threading.Event(), threading.Event()

    def slow_scan(verbose=False):
        started.set()
        release.wait(5)
    monkeypatch.setattr(b, "scan", slow_scan, raising=False)
    monkeypatch.setattr(b, "remind", lambda: None, raising=False)
    b.scan_async()
    assert started.wait(5)
    b.scan_async(verbose=True)                                    # a second one is refused, not queued
    assert "already running" in b.tg.sent[-1][0]
    release.set()


def test_without_a_browser_the_bot_sends_the_form_link(tbot, monkeypatch):
    """On a phone (no Playwright/Chromium) Apply must degrade to 'open the link yourself'."""
    def no_browser():
        raise ModuleNotFoundError("No module named 'playwright'")
    monkeypatch.setattr(apply, "FormSession", no_browser)
    b = tbot
    say(b, "/formtest https://docs.google.com/forms/d/e/abc/viewform")
    text = b.tg.sent[-1][0]
    assert "can't fill forms automatically" in text and "https://docs.google.com/forms/d/e/abc/viewform" in text
    assert b.flow is None
