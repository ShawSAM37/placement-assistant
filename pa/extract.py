"""Turn a placement mail into structured data using the LLM."""
from datetime import date

from . import llm

SYSTEM = """You extract structured data from college placement emails sent to students.
Reply with ONE JSON object and nothing else. Use null for anything the email does not
explicitly state. Never guess or infer numbers. Dates must be ISO: "YYYY-MM-DD" or
"YYYY-MM-DD HH:MM" (24h); resolve relative years using the mail date.

Schema:
{
 "is_placement": true|false,          // false for newsletters, fees, exams, events, spam
 "kind": "drive"|"shortlist"|"test"|"interview"|"result"|"reminder"|"other",
 "company": string|null,
 "role": string|null,
 "category": string|null,             // e.g. "Dream", "Super Dream", "Normal", "Internship"
 "ctc": string|null,                  // as written, e.g. "12 LPA"
 "location": string|null,
 "deadline": string|null,             // registration / application deadline
 "event_datetime": string|null,       // date of test / interview / result, if any
 "min_cgpa": number|null,
 "min_10th": number|null,             // percent
 "min_12th": number|null,             // percent
 "branches": [string]|null,           // eligible branches, KEEPING the programme word if stated, e.g.
                                      // "M.Tech CSE" or "B.Tech ECE"; null if not stated; ["ALL"] if open to all
 "max_current_backlogs": number|null, // 0 means "no standing arrears"
 "grad_year": number|null,            // batch / passing-out year
 "apply_url": string|null,
 "apply_email": string|null,
 "apply_instructions": string|null,   // exact subject line / format / steps required, if any
 "documents": [string]|null,
 "other_conditions": string|null,     // ONLY conditions NOT already captured by the fields above
                                      // (e.g. an aptitude pre-screen). Do not repeat CGPA, branch, backlog,
                                      // batch or percentage rules here. null if there is nothing extra.
 "summary": string                    // one short sentence
}
For kind shortlist/test/interview/result, fill company, event_datetime and summary.
If one email lists several separate drives, return {"items": [ <object>, ... ]} instead."""

NUM = ("min_cgpa", "min_10th", "min_12th", "max_current_backlogs", "grad_year")


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(str(v).strip().rstrip("%"))
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def _clean(d: dict) -> dict:
    for k in NUM:
        d[k] = _num(d.get(k))
    b = d.get("branches")
    if isinstance(b, str):
        b = [x.strip() for x in b.replace("/", ",").split(",") if x.strip()]
    d["branches"] = [str(x) for x in b] if isinstance(b, list) and b else None
    for k in ("company", "role", "deadline", "apply_url", "apply_email", "other_conditions"):
        if isinstance(d.get(k), str) and not d[k].strip():
            d[k] = None
    d["is_placement"] = bool(d.get("is_placement"))
    d.setdefault("kind", "other")
    return d


def extract(subject: str, sender: str, mail_date: str, body: str) -> list[dict]:
    text = llm.scrub(body)[:9000]
    user = (f"Today: {date.today().isoformat()}\nMail date: {mail_date}\n"
            f"From: {sender}\nSubject: {subject}\n\n{text}")
    obj = llm.ask_json(SYSTEM, user, max_tokens=3500)
    items = obj["items"] if isinstance(obj.get("items"), list) else [obj]
    return [_clean(i) for i in items if isinstance(i, dict)]
