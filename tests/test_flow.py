"""End-to-end flow with the LLM and Telegram replaced by fakes (no network)."""
import pytest

from pa import apply, bot, config, db, eligibility, extract, mailbox, pipeline
from pa.eligibility import Profile

CDC = "cdc.placement@vitstudent.ac.in"
ME = Profile(name="Test Student", reg_no="23ABC0001", neo_id="Z9Y8X7W6", email="test.student@example.com", branch_aliases=["CSE"],
             grad_year=2027, cgpa=8.1, tenth_percent=88, twelfth_percent=84, current_backlogs=0,
             resume_path="", raw={"name": "Test Student"})

ACME = dict(is_placement=True, kind="drive", company="Acme", role="SDE", category="Dream", ctc="14 LPA",
            deadline="2099-01-01 17:00", min_cgpa=7.5, min_10th=70, min_12th=70, branches=["CSE", "IT"],
            max_current_backlogs=0, grad_year=2027, apply_url=None, apply_email="hr@acme.example",
            apply_instructions="Subject: SDE - <Name>", documents=["Resume"], other_conditions=None,
            summary="Acme hiring SDEs.")


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")


class FakeTG:
    chat_id = "42"

    def __init__(self):
        self.sent, self.photos = [], []

    def send(self, text, buttons=None):
        self.sent.append((text, buttons))

    def send_photo(self, path, caption=""):
        self.photos.append(path)

    def answer(self, *a, **k): pass
    def clear_buttons(self, *a, **k): pass


def make_bot(monkeypatch):
    b = bot.Bot.__new__(bot.Bot)
    b.tg, b.profile, b.previews, b.last_error = FakeTG(), ME, {}, None
    return b


def cb(action, drive_id):
    return {"id": "1", "data": f"{action}:{drive_id}", "message": {"chat": {"id": 42}, "message_id": 1}}


def test_pipeline_saves_and_dedups(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: [dict(ACME)])
    db.add_mail("m1", CDC, "Acme - Dream Internship - 2027 Batch", "Mon, 16 Nov 2026", "details")
    new, errs = pipeline.process_pending(ME)
    assert not errs and len(new) == 1 and new[0][0] == "drive"
    d = db.get_drive(new[0][1])
    assert d["verdict"] == eligibility.ELIGIBLE
    # a reminder mail about the same drive must not create a second notification
    db.add_mail("m2", CDC, "Reminder: Acme - Dream Internship - 2027 Batch", "Mon, 16 Nov 2026", "details")
    monkeypatch.setattr(extract, "extract", lambda *a, **k: pytest.fail("reminder must not cost a model request"))
    new2, _ = pipeline.process_pending(ME)
    assert new2 == []


def test_non_placement_mail_skipped_without_llm_call(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: pytest.fail("LLM must not be called"))
    db.add_mail("m3", "library@vit.ac.in", "Library timings", "d", "The library is open until 11pm.")
    pipeline.process_pending(ME)
    assert db.mails_in_state("skipped")


def test_rate_limit_leaves_mails_queued(monkeypatch):
    from pa import llm

    def boom(*a, **k):
        raise llm.RateLimited("2026-11-19 00:00")
    monkeypatch.setattr(extract, "extract", boom)
    db.add_mail("m4", CDC, "Beta Corp - Dream Internship - 2027 Batch", "Mon, 16 Nov 2026", "details")
    _, errs = pipeline.process_pending(ME)
    assert errs and len(db.mails_in_state("new")) == 1 and not db.mails_in_state("failed")


def test_schedule_mail_needs_no_llm(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: pytest.fail("schedule mails must not use the LLM"))
    db.add_mail("m5", CDC, "Acme online test is scheduled on 30th November 2026 by 5.00 pm - Own location",
                "Mon, 16 Nov 2026", "Join the test on time.")
    new, _ = pipeline.process_pending(ME)
    assert new[0][0] == "event" and new[0][1]["kind"] == "test"
    assert new[0][1]["when"] == "2026-11-30 17:00" and new[0][1]["company"] == "Acme"
    # the same mail as a "Re:" reply must not notify twice
    db.add_mail("m5b", CDC, "Re: Acme online test is scheduled on 30th November 2026 by 5.00 pm - Own location",
                "Mon, 16 Nov 2026", "Join the test on time.")
    assert pipeline.process_pending(ME)[0] == []


LIST = "Test shortlist\nNeo ID\nY1A4K4M2\nX2W6U4K0\n"


def _list_mail(mid, subject, ids, mine=False):
    body = LIST + ("Z9Y8X7W6\n" if mine else "") + ids
    db.add_mail(mid, CDC, subject, "Mon, 16 Nov 2026", body)


def test_selection_list_with_my_neo_id_notifies(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: pytest.fail("no LLM for lists"))
    _list_mail("m6", "Congratulations !! Amazon Super Dream Internship Selection list - 2027 Batch !!", "", mine=True)
    new, _ = pipeline.process_pending(ME)
    assert new[0][1]["kind"] == "selected" and new[0][1]["mine"] is True and new[0][1]["company"] == "Amazon"


def test_list_without_me_is_silent(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: pytest.fail("no LLM for lists"))
    _list_mail("m7", "Congratulations !! Amazon Super Dream Internship Selection list - 2027 Batch !!", "", mine=False)
    new, errs = pipeline.process_pending(ME)
    assert new == [] and errs == []


def test_shortlisted_for_test_is_personal(monkeypatch):
    _list_mail("m8", "Alstom Online Test is scheduled on 14th Nov 2026 by 5.00 pm @ Own location", "", mine=True)
    new, _ = pipeline.process_pending(ME)
    assert new[0][1]["kind"] == "test" and new[0][1]["mine"] is True


def test_missing_neo_id_defers_instead_of_dropping(monkeypatch):
    no_neo = Profile(name="T", reg_no="23ABC0001", grad_year=2027)
    _list_mail("m9", "Congratulations !! Amazon Super Dream Internship Selection list - 2027 Batch !!", "", mine=True)
    new, errs = pipeline.process_pending(no_neo)
    assert new == [] and errs and len(db.mails_in_state("new")) == 1   # still queued
    new, _ = pipeline.process_pending(ME)                              # after neo_id is set
    assert new and new[0][1]["mine"] is True


def test_notice_is_forwarded_once(monkeypatch):
    db.add_mail("m10", CDC, "1.5x Eligibility for IT Services companies Selected Students", "Mon, 16 Nov 2026", "x")
    db.add_mail("m11", CDC, "Re: 1.5x Eligibility for IT Services companies Selected Students", "Mon, 16 Nov 2026", "x")
    new, _ = pipeline.process_pending(ME)
    assert len(new) == 1 and new[0][1]["kind"] == "notice"


def test_other_programme_registration_never_reaches_llm(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: pytest.fail("MBA drive must not use the LLM"))
    db.add_mail("m12", CDC, "Zepto - Dream Internship - MBA - 2027 Batch !", "Mon, 16 Nov 2026", "x")
    assert pipeline.process_pending(ME) == ([], [])


def test_pasted_app_text_uses_llm(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: [dict(ACME)])
    pipeline.add_pasted("Acme is hiring SDEs. CGPA 7.5. Branch CSE.")
    new, _ = pipeline.process_pending(ME)
    assert new and new[0][0] == "drive"


def _drive_id(monkeypatch):
    monkeypatch.setattr(extract, "extract", lambda *a, **k: [dict(ACME)])
    db.add_mail("m1", CDC, "Acme - Dream Internship - 2027 Batch", "Mon, 16 Nov 2026", "details")
    return pipeline.process_pending(ME)[0][0][1]


def test_dry_run_never_sends_and_never_marks_applied(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_SUBMIT", False)
    monkeypatch.setattr(apply, "draft_email", lambda d, p: {"to": "hr@acme.example", "subject": "S", "body": "B"})
    sent = []
    monkeypatch.setattr(apply, "send_email", lambda *a, **k: sent.append(a))
    did = _drive_id(monkeypatch)
    b = make_bot(monkeypatch)
    b.on_callback(cb("ap", did))
    assert "Final approval?" in b.tg.sent[-1][0]
    assert sent == []                       # preview alone sends nothing
    b.on_callback(cb("ok", did))
    assert "DRY RUN" in b.tg.sent[-1][0]
    assert sent == [] and db.get_drive(did)["status"] != "applied"


def test_live_mode_sends_only_after_confirm(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_SUBMIT", True)
    monkeypatch.setattr(apply, "draft_email", lambda d, p: {"to": "hr@acme.example", "subject": "S", "body": "B"})
    sent = []
    monkeypatch.setattr(apply, "send_email", lambda msg, resume: sent.append(msg))
    did = _drive_id(monkeypatch)
    b = make_bot(monkeypatch)
    b.on_callback(cb("ap", did))
    assert sent == []
    b.on_callback(cb("ok", did))
    assert len(sent) == 1 and db.get_drive(did)["status"] == "applied"
    b.on_callback(cb("ok", did))            # double tap: preview is gone, must not resend
    assert len(sent) == 1


def test_cancel_sends_nothing(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_SUBMIT", True)
    monkeypatch.setattr(apply, "draft_email", lambda d, p: {"to": "a@b.c", "subject": "S", "body": "B"})
    sent = []
    monkeypatch.setattr(apply, "send_email", lambda *a, **k: sent.append(a))
    did = _drive_id(monkeypatch)
    b = make_bot(monkeypatch)
    b.on_callback(cb("ap", did))
    b.on_callback(cb("no", did))
    b.on_callback(cb("ok", did))
    assert sent == []


def test_only_owner_can_control_bot():
    from pa.telegram import Telegram
    t = Telegram(token="x", chat_id="42")
    good = {"message": {"chat": {"id": 42}, "from": {"id": 42}, "text": "hi"}}
    stranger = {"message": {"chat": {"id": 99}, "from": {"id": 99}, "text": "hi"}}
    in_group = {"message": {"chat": {"id": 42}, "from": {"id": 7}, "text": "hi"}}
    assert t.authorized(good) and not t.authorized(stranger) and not t.authorized(in_group)


def test_parse_html_mail_keeps_links_and_attachments():
    raw = (b"From: a@b.c\nSubject: =?utf-8?q?Drive?=\nMessage-ID: <1@x>\nMIME-Version: 1.0\n"
           b"Content-Type: multipart/mixed; boundary=B\n\n--B\nContent-Type: text/html\n\n"
           b"<p>Register <a href='https://forms.gle/abc'>here</a></p><style>x{}</style>\n--B\n"
           b"Content-Type: application/pdf\nContent-Disposition: attachment; filename=list.pdf\n\nxx\n--B--\n")
    m = mailbox.parse_message(raw)
    assert "https://forms.gle/abc" in m["body"] and "list.pdf" in m["body"] and "x{}" not in m["body"]
    assert m["msgid"] == "<1@x>"


def test_scrub_removes_phone_and_regno():
    from pa import llm
    out = llm.scrub("Call 9876543210 or +91 9876543210, student 23BCE1234")
    assert "9876543210" not in out and "23BCE1234" not in out


def test_extract_cleans_model_output(monkeypatch):
    from pa import llm
    raw = {"is_placement": True, "kind": "drive", "company": "X", "min_cgpa": "7.5", "min_12th": "70%",
           "branches": "CSE/IT", "max_current_backlogs": "0", "grad_year": "2027", "deadline": ""}
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"items": [raw]})
    d = extract.extract("s", "f", "d", "body")[0]
    assert d["min_cgpa"] == 7.5 and d["min_12th"] == 70 and d["branches"] == ["CSE", "IT"]
    assert d["max_current_backlogs"] == 0 and d["grad_year"] == 2027 and d["deadline"] is None


def test_get_updates_passes_poll_timeout_and_http_timeout(monkeypatch):
    """Regression: 'timeout' was passed twice to call(), crashing the bot loop."""
    import httpx
    from pa.telegram import Telegram
    seen = {}

    class R:
        def json(self): return {"ok": True, "result": []}

    def fake_post(url, json=None, timeout=None, **k):
        seen.update(json=json, timeout=timeout)
        return R()
    monkeypatch.setattr(httpx, "post", fake_post)
    Telegram(token="x", chat_id="1").updates(offset=5, timeout=20)
    assert seen["json"]["timeout"] == 20 and seen["json"]["offset"] == 5 and seen["timeout"] == 35


def test_announce_skips_past_events_and_quiets_rejects_on_first_run(monkeypatch):
    b = make_bot(monkeypatch)
    past = {"company": "Old Co", "kind": "test", "when": "2020-01-01 10:00", "summary": "x", "mine": None}
    future = {"company": "New Co", "kind": "test", "when": "2099-01-01 10:00", "summary": "x", "mine": None}
    b.announce([("event", past), ("event", future)])
    assert len(b.tg.sent) == 1 and "New Co" in b.tg.sent[0][0]
    # a drive that is not for me: silent on the first run, announced afterwards
    monkeypatch.setattr(extract, "extract", lambda *a, **k: [dict(ACME, min_cgpa=9.5)])
    db.add_mail("m1", CDC, "Acme - Dream Internship - 2027 Batch", "Mon, 16 Nov 2026", "details")
    did = pipeline.process_pending(ME)[0][0][1]
    b.tg.sent.clear()
    b.announce([("drive", did)], quiet=True)
    assert b.tg.sent == [] and db.get_drive(did)["status"] == "skipped"
