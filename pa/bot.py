"""Telegram bot: scans mail, announces drives, and handles approvals."""
import re
import threading
import time
import traceback
from datetime import datetime, timedelta

from . import apply, config, db, formflow, mailbox, pipeline, providers
from .eligibility import ELIGIBLE, EXPIRED, NEEDS_CHECK, NOT_ELIGIBLE, Profile, load_profile, parse_dt
from .telegram import Telegram

ICON = {ELIGIBLE: "✅", NEEDS_CHECK: "❓", NOT_ELIGIBLE: "❌", EXPIRED: "⌛"}
MARK = {"pass": "✓", "fail": "✗", "unknown": "?"}
HELP = ("Placement assistant\n"
        "/scan - check mail now\n/drives - open drives\n/drive <id> - details\n"
        "/profile - what I know about you\n/mode - dry-run or live\n/providers - free LLM providers and limits\n"
        "/formtest [url] - try the form filler (demo form if no url); nothing is submitted\n"
        "/cancel - stop the form I'm filling\n/answers - answers I remember for forms\n/forget <n|all> - forget them\n"
        "Paste or forward any announcement from the placement app and I'll process it.")


def fmt_drive(d, detail=False):
    x = d["data"]
    head = f"{ICON.get(d['verdict'], '')} #{d['id']} {x.get('company')} - {x.get('role') or 'role not stated'}"
    if x.get("category"):
        head += f" ({x['category']})"
    lines = [head, f"CTC: {x.get('ctc') or '-'} | Deadline: {x.get('deadline') or 'not stated'}",
             f"Verdict: {d['verdict']}"]
    lines += [f"  {MARK[s]} {t}" for s, t in d["reasons"]]
    if x.get("summary"):
        lines.append(f"\n{x['summary']}")
    route = x.get("apply_url") or x.get("apply_email")
    lines.append(f"Apply via: {route or 'not stated (check app/mail)'}")
    if detail and x.get("apply_instructions"):
        lines.append(f"Instructions: {x['apply_instructions']}")
    if detail and x.get("documents"):
        lines.append(f"Documents: {', '.join(x['documents'])}")
    return "\n".join(lines)


TEST_ID = -1                                  # preview slot used by /formtest (never a real drive)
DEMO_FORM = config.ROOT / "demo" / "placement_form.html"

HEAD = {"selected": "🎉 YOU ARE ON THE SELECTION LIST", "shortlisted": "🎯 YOU ARE SHORTLISTED",
        "selected_unverified": "📋 Selection list posted (could not read the IDs - check the mail)",
        "shortlisted_unverified": "📋 Shortlist posted (could not read the IDs - check the mail)",
        "test": "📝 Test", "interview": "🗣 Interview", "next_round": "➡️ Next round",
        "ppt": "🎤 Pre-placement talk", "group_discussion": "👥 Group discussion",
        "physical": "🏢 Physical selection", "round": "➡️ Selection process", "notice": "📢 CDC notice"}


def fmt_event(e):
    head = HEAD.get(e["kind"], "📌 " + e["kind"].replace("_", " "))
    if e.get("mine") and e["kind"] not in ("selected", "shortlisted"):
        head = "🎯 YOU ARE SHORTLISTED - " + head.split(" ", 1)[-1]
    lines = [head, f"{e['company']}" if e["company"] and e["kind"] != "notice" else ""]
    if e.get("when"):
        lines.append(f"When: {e['when']}")
    if e.get("summary") and e["kind"] in ("notice", "selected", "shortlisted") or "POSTPONED" in (e.get("summary") or ""):
        lines.append(e["summary"])
    return "\n".join(l for l in lines if l)


class Bot:
    flow = None                  # the interactive form run in progress (one at a time)
    flow_msg = None              # the Telegram message holding the current question's buttons
    _flow_seq = 0

    def __init__(self):
        self.tg = Telegram()
        self.profile: Profile = load_profile()
        self.previews: dict[int, apply.Preview] = {}
        self.last_error = None
        self._scan_lock = threading.Lock()

    def scan_async(self, verbose=False):
        """Scan in the background so the bot keeps answering Telegram while mail is being processed."""
        if not self._scan_lock.acquire(blocking=False):
            if verbose:
                self.tg.send("A scan is already running.")
            return

        def job():
            try:
                self.scan(verbose=verbose)
                self.remind()
            except Exception as e:
                traceback.print_exc()
                self._report_error(f"Scan failed: {e}")
            finally:
                self._scan_lock.release()
        threading.Thread(target=job, daemon=True).start()

    # ------------------------------------------------------------ notifications
    def announce(self, items, quiet=False):
        """quiet=True (first run): skip 'not for you' notes so old mail does not flood the chat."""
        today = datetime.now().strftime("%Y-%m-%d")
        for kind, ref in items:
            if kind == "drive":
                d = db.get_drive(ref)
                if d["verdict"] in (ELIGIBLE, NEEDS_CHECK):
                    self.tg.send("🆕 New drive\n" + fmt_drive(d),
                                 [[("Apply", f"ap:{ref}"), ("Skip", f"sk:{ref}")]])
                    db.set_status(ref, "notified")
                else:
                    if not quiet:
                        self.tg.send("ℹ️ Not for you\n" + fmt_drive(d))
                    db.set_status(ref, "skipped")
            else:
                dates = re.findall(r"\d{4}-\d{2}-\d{2}", ref.get("when") or "")
                if not (dates and max(dates) < today):   # skip events that already happened
                    self.tg.send(fmt_event(ref))
                if ref.get("id"):
                    db.mark_event_announced(ref["id"])

    def catchup(self):
        """On startup: announce anything stored but never announced (e.g. the bot was stopped mid-scan)."""
        items = [("drive", d["id"]) for d in db.list_drives({"new"})
                 if d["verdict"] in (ELIGIBLE, NEEDS_CHECK)]
        items += [("event", {"id": e["id"], "company": e["company"], "kind": e["kind"], "when": e["when_text"],
                             "summary": e["summary"], "mine": None if e["mine"] is None else bool(e["mine"])})
                  for e in db.unannounced_events()]
        if items:
            self.announce(items)

    def scan(self, verbose=False):
        try:
            n = mailbox.fetch_new()
        except Exception as e:
            self._report_error(f"Mail fetch failed: {e}")
            n = 0
        pipeline.retry_failed()
        items, errors = pipeline.process_pending(self.profile)
        first = db.kv_get("bootstrapped") is None
        self.announce(items, quiet=first)
        if first and not errors:
            db.kv_set("bootstrapped", "1")
            open_n = sum(1 for k, r in items if k == "drive" and db.get_drive(r)["status"] == "notified")
            self.tg.send(f"Indexed your recent mail: {len(items)} items, {open_n} open drives sent above. "
                         "Past events and drives that are not for you were skipped quietly.")
        if errors:
            self._report_error("Could not process some mails:\n" + "\n".join(errors[:5]))
        if verbose:
            self.tg.send(f"Scan done: {n} new mails, {len(items)} new drives/updates.")

    def _report_error(self, msg):
        if msg != self.last_error:   # don't spam the same error every scan
            self.last_error = msg
            self.tg.send("⚠️ " + msg)

    def remind(self):
        now = datetime.now()
        for d in db.list_drives({"notified", "approved"}):
            dl = parse_dt(d["deadline"])
            if dl and now < dl < now + timedelta(hours=24) and not db.action_exists(d["id"], "reminded"):
                self.tg.send("⏰ Deadline within 24h\n" + fmt_drive(d), [[("Apply", f"ap:{d['id']}")]])
                db.log_action(d["id"], "reminded")

    # ----------------------------------------------------------------- handlers
    def on_message(self, m):
        text = (m.get("text") or m.get("caption") or "").strip()
        if not text:
            return
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if self.flow and not self.flow.finished and not text.startswith("/"):
            return self._flow_text(m, text)          # a reply to the question I just asked
        if cmd in ("/start", "/help"):
            self.tg.send(HELP)
        elif cmd == "/cancel":
            if self.flow and not self.flow.finished:
                self.flow.close()
                self.flow, self.flow_msg = None, None
                self.tg.send("Cancelled. Nothing was submitted.")
            else:
                self.tg.send("Nothing to cancel.")
        elif cmd == "/answers":
            items = db.answers_list()
            self.tg.send("\n".join(f"{i}. {a['label']}: {formflow._fmt(a['value'])}" for i, a in enumerate(items, 1))
                         + "\n\n/forget <n> or /forget all" if items else "I don't remember any form answers yet.")
        elif cmd == "/forget":
            n = db.answer_forget(arg.strip().lower()) if arg.strip() else 0
            self.tg.send(f"Forgot {n} answer(s)." if n else "Usage: /forget <number> or /forget all")
        elif cmd == "/scan":
            self.tg.send("Scanning...")
            self.scan_async(verbose=True)
        elif cmd == "/drives":
            ds = db.list_drives({"notified", "approved", "new"})
            self.tg.send("\n\n".join(f"{ICON.get(d['verdict'], '')} #{d['id']} {d['data'].get('company')} - "
                                     f"{d['data'].get('role') or ''}  (deadline {d['deadline'] or '?'})" for d in ds[:15])
                         or "No open drives.")
        elif cmd == "/drive":
            d = db.get_drive(int(arg)) if arg.strip().isdigit() else None
            self.tg.send(fmt_drive(d, True) if d else "Usage: /drive <id>",
                         [[("Apply", f"ap:{d['id']}"), ("Skip", f"sk:{d['id']}")]] if d else None)
        elif cmd == "/profile":
            p = self.profile
            self.tg.send(f"{p.name} ({p.reg_no})\nCGPA {p.cgpa} | 10th {p.tenth_percent} | 12th {p.twelfth_percent}\n"
                         f"Backlogs {p.current_backlogs} | Batch {p.grad_year}\nBranch: {', '.join(p.branch_aliases)}")
        elif cmd == "/formtest":
            self._formtest(arg.strip())
        elif cmd == "/providers":
            self.tg.send(providers.format_status())
        elif cmd == "/mode":
            self.tg.send("LIVE: approvals really send/submit." if config.ALLOW_SUBMIT else
                         "DRY RUN: approvals only report what would happen. Set PA_ALLOW_SUBMIT=1 in .env to go live.")
        elif cmd.startswith("/"):
            self.tg.send(HELP)
        else:
            pipeline.add_pasted(text if cmd != "/add" else arg)
            self.tg.send("Got it, processing...")
            self.scan_async()

    def on_callback(self, cb):
        data, msg = cb["data"], cb["message"]
        if data.startswith("f:"):
            return self._flow_button(cb)
        action, _, ref = data.partition(":")
        drive_id = int(ref)
        if drive_id == TEST_ID:
            return self._on_formtest_callback(cb, action)
        d = db.get_drive(drive_id)
        if not d:
            return self.tg.answer(cb["id"], "Unknown drive")
        self.tg.answer(cb["id"])
        if action == "sk":
            self.tg.clear_buttons(msg)
            db.set_status(drive_id, "skipped")
            self.tg.send(f"Skipped #{drive_id} {d['data'].get('company')}.")
        elif action == "ap":
            self.tg.clear_buttons(msg)
            if d["status"] == "applied":
                return self.tg.send("Already applied to this one.")
            if apply.is_form_url(d["data"].get("apply_url")):
                return self._start_flow(drive_id, d, d["data"]["apply_url"])
            self.tg.send("Preparing the application (nothing is sent yet)...")
            prev = apply.prepare(d, self.profile)
            self._drop_preview(drive_id)
            self.previews[drive_id] = prev
            self._send_preview(drive_id, prev, f"#{drive_id} {d['data'].get('company')}")
        elif action == "ok":
            self.tg.clear_buttons(msg)
            prev = self.previews.pop(drive_id, None)
            if not prev:
                return self.tg.send("That preview expired (bot restarted?). Tap Apply again.")
            applied, result = apply.execute(prev, self.profile)
            db.log_action(drive_id, "apply", result)
            if applied:
                db.set_status(drive_id, "applied")
            self.tg.send(f"#{drive_id}: {result}")
        elif action == "no":
            self.tg.clear_buttons(msg)
            self._drop_preview(drive_id)
            self.tg.send("Cancelled. Nothing was sent.")

    def _send_preview(self, drive_id, prev, caption, test=False):
        """Screenshots (one per form page) + the filled/blank summary + the final-approval buttons."""
        shots = prev.screenshots or ([prev.screenshot] if prev.screenshot else [])
        for i, shot in enumerate(shots, 1):
            self.tg.send_photo(shot, f"{caption} - page {i}/{len(shots)}" if len(shots) > 1 else caption)
        if prev.kind == "manual":
            return self.tg.send(prev.text)
        if prev.payload.get("blocked") and not test:  # required questions blank: a real submit would fail
            return self.tg.send(prev.text, [[("Close", f"no:{drive_id}")]])
        label = "Send email" if prev.kind == "email" else "Submit form"
        if test:
            label += " (test: sends nothing)"
        self.tg.send(prev.text + "\n\nFinal approval?",
                     [[(f"✅ {label}", f"ok:{drive_id}"), ("Cancel", f"no:{drive_id}")]])

    def _formtest(self, url):
        """/formtest [url]: fill a form (the built-in demo by default) and show the preview. Never submits."""
        demo = not url
        self.tg.send("Form test on " + ("the demo form" if demo else url) +
                     ". I will fill what I can, ask you about the rest, then show a preview. "
                     "Nothing will be submitted.")
        self._drop_preview(TEST_ID)
        self._start_flow(TEST_ID, {"data": {"company": "Acme Technologies" if demo else "Form test",
                                            "role": "Software Engineer" if demo else ""}},
                         url or DEMO_FORM.as_uri(), test=True)

    # ---------------------------------------------------- interactive form filling
    def _start_flow(self, drive_id, drive, url, test=False):
        if self.flow and not self.flow.finished:
            return self.tg.send("I'm in the middle of another form. Finish it or send /cancel first.")
        stale = [k for k, p in self.previews.items() if p.session]     # one browser session at a time
        for k in stale:
            self._drop_preview(k)
        if stale:
            self.tg.send("(I closed an earlier form preview that was still waiting for your approval. "
                         "Tap Apply on it again if you still want it.)")
        self.tg.send("Opening the form... (nothing is submitted without your final approval)")
        try:
            session = apply.FormSession()
        except Exception as e:                       # e.g. on a phone, where no browser engine is available
            return self.tg.send("I can't fill forms automatically on this device "
                                f"({type(e).__name__}). Open the form yourself:\n{url}\n"
                                "Your details are in /profile and your answers in /answers.")
        self._flow_seq += 1
        self.flow = formflow.FormFlow(session, self.profile, drive, self._flow_seq, url, test=test)
        self.flow.drive_id = drive_id
        self._flow_show(self.flow.start())

    def _flow_buttons(self, buttons):
        f = self.flow
        return [[(label, f"f:{f.id}:{f.seq}:{code}") for label, code in row] for row in buttons] if buttons else None

    def _flow_show(self, res):
        flow = self.flow
        if res is None or flow is None:
            return
        if res.kind == "edit" and self.flow_msg:
            return self.tg.edit_buttons(self.flow_msg, self._flow_buttons(res.buttons))
        if res.kind in ("prompt", "edit"):
            if self.flow_msg:
                self.tg.clear_buttons(self.flow_msg)        # the previous question is answered
            self.flow_msg = self.tg.send(res.text, self._flow_buttons(res.buttons))
            return
        self.flow, self.flow_msg = None, None
        if res.kind == "final":
            prev = apply.Preview("form", res.text, {"url": flow.url, "blocked": flow.blocked}, flow.s.shot,
                                 flow.s, screenshots=list(flow.s.shots))
            self._drop_preview(flow.drive_id)
            self.previews[flow.drive_id] = prev
            return self._send_preview(flow.drive_id, prev, "Form test" if flow.test else f"#{flow.drive_id} "
                                      f"{flow.drive['data'].get('company')}", test=flow.test)
        if res.kind == "blocked" and flow.s.shot:
            try:
                self.tg.send_photo(flow.s.shot, "Where the form stopped")
            except Exception:
                pass
        self.tg.send(res.text)
        flow.close()

    def _flow_text(self, m, text):
        was_sensitive = bool(self.flow.current and self.flow.current["kind"] == "sensitive")
        res = self.flow.on_text(text)
        if was_sensitive:
            self.tg.delete_message(m)                        # don't leave Aadhaar / PAN etc. in the chat
        if res is None:
            return self.tg.send("Please use the buttons above, or /cancel.")
        self._flow_show(res)

    def _flow_button(self, cb):
        try:
            _, fid, seq, code = cb["data"].split(":", 3)
        except ValueError:
            return self.tg.answer(cb["id"], "Unknown button")
        f = self.flow
        if not f or f.finished or str(f.id) != fid or str(f.seq) != seq:
            return self.tg.answer(cb["id"], "That question is no longer active.")
        self.tg.answer(cb["id"])
        self._flow_show(f.on_button(code))

    def _on_formtest_callback(self, cb, action):
        self.tg.answer(cb["id"])
        self.tg.clear_buttons(cb["message"])
        self._drop_preview(TEST_ID)
        self.tg.send("✅ Test approved. In a real application this tap would submit the form; "
                     "this was only a test, so nothing was submitted." if action == "ok"
                     else "Cancelled. Nothing was submitted.")

    def _drop_preview(self, drive_id):
        prev = self.previews.pop(drive_id, None)
        if prev and prev.session:
            prev.session.close()

    # --------------------------------------------------------------------- loop
    def run(self):
        mode = "LIVE" if config.ALLOW_SUBMIT else "DRY RUN"
        self.tg.send(f"Placement assistant online ({mode}). /help for commands.")
        offset, next_scan = None, 0
        self.catchup()
        while True:
            try:
                if time.time() >= next_scan:
                    self.scan_async()
                    next_scan = time.time() + config.SCAN_MINUTES * 60
                if self.flow and not self.flow.finished and time.time() - self.flow.last > 2700:
                    self.flow.close()
                    self.flow, self.flow_msg = None, None
                    self.tg.send("The form timed out after 45 minutes of silence, so I closed it. "
                                 "Your answers are remembered; tap Apply again to continue.")
                for u in self.tg.updates(offset, timeout=20):
                    offset = u["update_id"] + 1
                    if not self.tg.authorized(u):
                        continue
                    try:
                        if "callback_query" in u:
                            self.on_callback(u["callback_query"])
                        elif "message" in u:
                            self.on_message(u["message"])
                    except Exception as e:
                        traceback.print_exc()
                        self.tg.send(f"⚠️ Error handling that: {e}")
            except KeyboardInterrupt:
                raise
            except Exception:
                traceback.print_exc()
                time.sleep(15)
