"""mail -> sorter (rules) -> [LLM only for new drive announcements] -> DB. Returns what is new."""
import hashlib
import re
from datetime import datetime

from . import db, eligibility, extract, llm, sorter
from .eligibility import Profile

MY_PROGRAMS = ("btech",)
# Repeats of an announcement we already hold: don't spend a model request on them.
DUP_MODS = {"re", "fwd", "fw", "reminder", "finalreminder", "urgent", "reregistration", "reportimmediately"}
LLM_DRIVE_KINDS = {"drive", "reminder"}
LLM_UPDATE_KINDS = {"shortlist", "test", "interview", "result"}


def _mail_year(date_str: str) -> int:
    m = re.search(r"20\d\d", date_str or "")
    return int(m.group(0)) if m else datetime.now().year


def _when(s: sorter.Sorted):
    if not s.dates:
        return None
    return " & ".join(s.dates) + (f" {s.time}" if s.time else "")


def _event(mail, company, kind, when, summary, mine=None, key_extra=""):
    key = f"{(company or '').lower()}|{kind}|{when}|{mine}|{key_extra}"
    event_id = db.add_event(mail["msgid"], company, kind, when, summary, key, mine)
    if not event_id:
        return []
    return [("event", {"id": event_id, "company": company, "kind": kind, "when": when,
                       "summary": summary, "mine": mine})]


def _core(subject: str) -> str:
    return re.sub(r"\W+", "", sorter.clean_subject(subject)[0].lower())


def _llm_drive(mail: dict, profile: Profile) -> list[tuple]:
    out = []
    for it in extract.extract(mail["subject"], mail["sender"], mail["date"], mail["body"]):
        if not it["is_placement"] or not it.get("company"):
            continue
        if it["kind"] in LLM_UPDATE_KINDS:
            out += _event(mail, it["company"], it["kind"], it.get("event_datetime"), it.get("summary") or "",
                          key_extra=mail["msgid"])
        elif it["kind"] in LLM_DRIVE_KINDS or it.get("apply_url") or it.get("apply_email") \
                or it.get("min_cgpa") is not None:
            verdict, reasons = eligibility.check(it, profile)
            drive_id, is_new = db.save_drive(mail["msgid"], it, verdict, reasons)
            if is_new:
                out.append(("drive", drive_id))
    return out


def process_mail(mail: dict, profile: Profile):
    """Returns (items, defer). items: [("drive", id) | ("event", dict)]. defer=True means
    'cannot judge yet, keep this mail queued' (e.g. Neo ID not configured)."""
    if mail["source"] != "mail":   # pasted from the placement app: no sender/subject rules apply
        return _llm_drive(mail, profile), False

    s = sorter.sort_mail(mail["sender"], mail["subject"], _mail_year(mail["date"]), profile.grad_year, MY_PROGRAMS)
    if s.cls in (sorter.IGNORE, sorter.PROMO):
        return [], False
    if s.cls == sorter.NOTICE:
        return _event(mail, "CDC", "notice", None, mail["subject"], key_extra=_core(mail["subject"])), False

    if s.cls in (sorter.SELECTION, sorter.SHORTLIST, sorter.SCHEDULE):
        body = mail["body"]
        ids = sorter.neo_ids(body)
        mine = sorter.on_list(body, profile.neo_id, profile.reg_no)  # True / False / None (no list)
        if ids and not profile.neo_id and mine is not True:
            return [], True                      # a list, but I don't know who "me" is yet
        if ids and mine is False:
            return [], False                     # a list and I'm not on it: stay quiet
        if s.cls == sorter.SCHEDULE:
            kind = s.event or "round"
            summary = f"{s.company}: {kind.replace('_', ' ')}" + (" - POSTPONED" if s.postponed else "")
            return _event(mail, s.company, kind, _when(s), summary, mine,
                          key_extra=("postponed" if s.postponed else "")), False
        kind = "selected" if s.cls == sorter.SELECTION else "shortlisted"
        if mine is None:                         # list not readable (image / unsupported attachment)
            kind += "_unverified"
        return _event(mail, s.company, kind, None, mail["subject"], mine, key_extra=_core(mail["subject"])), False

    # REGISTRATION: the only class that needs the model (eligibility text is free-form)
    if set(s.modifiers) & DUP_MODS and s.company and db.find_drive_by_company(s.company):
        return [], False
    return _llm_drive(mail, profile), False


def process_pending(profile: Profile) -> tuple[list[tuple], list[str]]:
    """Process every queued mail. Returns (new_items, errors)."""
    new, errors = [], []
    for mail in db.mails_in_state("new"):
        try:
            items, defer = process_mail(mail, profile)
            new += items
            if defer:
                errors.append("Add neo_id to profile.yaml so I can tell if you're on selection/shortlist lists.")
            else:
                db.set_mail_state(mail["msgid"], "done" if items or mail["source"] != "mail" else "skipped")
        except llm.RateLimited as e:  # leave this and the remaining mails queued for later
            errors.append(str(e))
            break
        except Exception as e:  # keep going; retry failed mails next scan
            errors.append(f"{mail['subject'][:60]}: {e}")
            db.set_mail_state(mail["msgid"], "failed")
    return new, list(dict.fromkeys(errors))


def add_pasted(text: str, source="telegram") -> str:
    """Store text pasted/forwarded from the placement app as a pseudo-mail."""
    msgid = f"{source}-{hashlib.sha1(text.encode()).hexdigest()[:16]}"
    first = text.strip().splitlines()[0][:80] if text.strip() else "pasted"
    db.add_mail(msgid, source, first, datetime.now().isoformat(timespec="minutes"), text, source=source)
    return msgid


def retry_failed():
    for m in db.mails_in_state("failed"):
        db.set_mail_state(m["msgid"], "new")
