"""CLI:  python -m pa <command>"""
import argparse
import sys

from . import config, db, eligibility, pipeline


def cmd_run(_):
    from .bot import Bot
    Bot().run()


def cmd_telegram_id(_):
    """Prints the chat id of whoever messaged your bot (send it any message first)."""
    from .telegram import Telegram
    tg = Telegram(chat_id="0")
    ups = tg.updates(timeout=1)
    if not ups:
        print("No messages yet. Open your bot in Telegram, press Start / send 'hi', then rerun this.")
    for u in ups:
        m = u.get("message") or {}
        c = m.get("chat", {})
        print(f"chat id: {c.get('id')}  name: {c.get('first_name')} {c.get('last_name', '')}  @{c.get('username')}")


def cmd_check_profile(_):
    p = eligibility.load_profile()
    print(f"OK: {p.name} ({p.reg_no}) CGPA {p.cgpa}, batch {p.grad_year}, branch aliases {p.branch_aliases}")


def cmd_extract_file(a):
    """Test the extractor + eligibility on a saved mail (a .txt file). No mail/Telegram needed."""
    p = eligibility.load_profile()
    text = open(a.path, encoding="utf-8").read()
    msgid = pipeline.add_pasted(text, source="file")
    mail = next(m for m in db.mails_in_state("new") if m["msgid"] == msgid)
    from .bot import fmt_drive
    for kind, ref in pipeline.process_mail(mail, p):
        if kind == "drive":
            print(fmt_drive(db.get_drive(ref), detail=True))
        else:
            print("EVENT:", ref)
    db.set_mail_state(msgid, "done")


def cmd_scan(_):
    from . import mailbox
    n = mailbox.fetch_new()
    items, errors = pipeline.process_pending(eligibility.load_profile())
    print(f"{n} new mails, {len(items)} new drives/updates, {len(errors)} errors")
    for e in errors:
        print(" !", e)


def cmd_form_test(a):
    """Fill a form with the real model. Questions are asked here in the terminal: type a button code
    (e.g. o1) or a text answer. Never submits."""
    from . import apply, formflow
    from .bot import DEMO_FORM
    flow = formflow.FormFlow(apply.FormSession(), eligibility.load_profile(),
                             {"data": {"company": "Acme Technologies", "role": "Software Engineer"}}, 1,
                             a.url or DEMO_FORM.as_uri(), test=True)
    res = flow.start()
    while res.kind in ("prompt", "edit"):
        print("\n" + res.text)
        codes = {c for row in res.buttons or [] for _, c in row}
        for row in res.buttons or []:
            print("   " + "   ".join(f"[{c}] {l}" for l, c in row))
        try:
            raw = input("> ").strip()
        except EOFError:
            print("(no more input)")
            break
        res = flow.on_button(raw) if raw in codes else flow.on_text(raw)
        if res is None:
            print("(not understood)")
            res = flow._prompt()
    print("\n" + "=" * 60)
    print(res.kind.upper() + ":", res.text if res.kind != "prompt" else "(stopped)")
    print("\nscreenshots:", *flow.s.shots, sep="\n  ")
    flow.close()


def cmd_providers(_):
    from . import providers
    print(providers.format_status())


def cmd_llm_test(_):
    """One tiny request through the provider chain (uses 1 request of the first available provider)."""
    from . import providers
    text, name = providers.chat_ex([{"role": "user", "content": "Reply with exactly: OK"}], max_tokens=20)
    print(f"answered by {name}: {text[:60]!r}")


def cmd_login_browser(_):
    from . import apply
    apply.login_browser()


def main():
    ap = argparse.ArgumentParser(prog="pa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="start the bot").set_defaults(fn=cmd_run)
    sub.add_parser("scan", help="fetch + process mail once, no Telegram").set_defaults(fn=cmd_scan)
    sub.add_parser("telegram-id", help="find your Telegram chat id").set_defaults(fn=cmd_telegram_id)
    sub.add_parser("check-profile").set_defaults(fn=cmd_check_profile)
    f = sub.add_parser("form-test", help="fill a form with the real model and print the preview (never submits)")
    f.add_argument("url", nargs="?", default="")
    f.set_defaults(fn=cmd_form_test)
    sub.add_parser("providers", help="show free LLM providers, cooldowns, usage").set_defaults(fn=cmd_providers)
    sub.add_parser("llm-test", help="send one tiny request through the provider chain").set_defaults(fn=cmd_llm_test)
    sub.add_parser("login-browser", help="sign in to Google once for form filling").set_defaults(fn=cmd_login_browser)
    e = sub.add_parser("extract-file", help="test extraction on a saved mail text file")
    e.add_argument("path")
    e.set_defaults(fn=cmd_extract_file)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
