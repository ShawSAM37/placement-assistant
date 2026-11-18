"""Rule-based mail sorter. No LLM, no network.

Built from the real VIT CDC mail format (subjects are very regular), so most mails can be
classified, and many fully handled, without spending a model request.

Classes
  REGISTRATION   a company is announcing a drive            -> needs the LLM (eligibility text)
  SELECTION      "Congratulations ... Selection List"       -> check my Neo ID, no LLM
  SHORTLIST      "... shortlist ..."                        -> check my Neo ID, no LLM
  SCHEDULE       test / interview / next round / PPT        -> parse from subject, no LLM
  NOTICE         other CDC announcement                     -> forward subject only
  PROMO          webinars, contests, hackathons             -> ignore
  IGNORE         other senders / other batch / other programme
"""
import re
from dataclasses import dataclass, field

REGISTRATION, SELECTION, SHORTLIST, SCHEDULE, NOTICE, PROMO, IGNORE = (
    "REGISTRATION", "SELECTION", "SHORTLIST", "SCHEDULE", "NOTICE", "PROMO", "IGNORE")

# CDC / placement in the address or display name (also covers "'No Reply CDC Info' via <batch group>")
SENDER_RE = re.compile(r"(?=.*(?:cdc|placement))(?=.*vit(?:student)?\.ac\.in)", re.I | re.S)

_MOD = re.compile(
    r"^\s*(re[- ]?registration|re|fwd?|fw|updated?|reminder|final reminder|urgent|"
    r"report immediately|day\s*\d+|ppo)\s*[:!\-–]+[\s:!\-–]*", re.I)

PROGRAMS = {
    "mba": r"\bmba\b", "bba": r"\bbba\b", "bcom": r"\bb\.?\s?com\b",
    "mtech": r"\bm\.?\s?tech\b", "msc": r"\bm\.?\s?sc\b",
    "lifesci": r"\blife\s*sciences?\b", "btech": r"\bb\.?\s?tech\b|\bb\.?e\b",
}

EVENTS = [  # (name, regex) - first match wins
    ("next_round", r"next\s+round"), ("ppt", r"pre[- ]?placement\s+talk|\bppt\b"),
    ("group_discussion", r"group\s+discussion"), ("interview", r"\binterview"),
    ("test", r"online\s+test|virtual\s+assessments?|english\s+assessment|communication\s+test|\btest\b|assessment"),
    ("physical", r"physical\s+selection"), ("round", r"selection\s+process"),
]
_EVENT_CUT = re.compile(
    r"next\s+round|online\s+test|online\s+assessment|virtual\s+assessment|english\s+assessment|"
    r"communication\s+test|group\s+discussion|\binterview|pre[- ]?placement|\bppt\b|physical\s+selection|"
    r"selection\s+process|\btest\b", re.I)
_CAT_CUT = re.compile(
    r"super\s+dream|dream|regular|\bppo\b|selection|summer\s+internship|apprentices|internship|"
    r"\boffer\b|placement|registration|\bcore\b|diversity", re.I)

PROMO_RE = re.compile(r"webinar|student\s+ambassador|hackquest|\bsync\s+20\d\d|prize|\bppis?\b|hackathon|"
                      r"summersault|challenge|codevita|selector|rajasthan royals", re.I)
REG_RE = re.compile(r"registration|\bdream\b|\bregular\s+(?:internship|offer)|lakhs?\s+hiring|"
                    r"coming\s+to\s+your\s+campus|graduate\s+trainee|\bbatch\b|\bhiring\b|\bdeadline\b", re.I)
# CDC policy / process notices that mention "batch" or "internship" but are not a drive
NOTICE_RE = re.compile(r"guidelines|non[- ]?cdc|\beligibility\s+for\b|\bvtop\b|kind\s+attn", re.I)

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                      "sep", "oct", "nov", "dec"], 1)}
_DATE_TXT = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-]*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
                       r"[\s,\-]*(\d{4}|\d{2})?(?!\d)", re.I)
_DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4}|\d{2})(?!\d)")
_TIME = re.compile(r"(?<!\d)(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)\b", re.I)


@dataclass
class Sorted:
    cls: str
    reason: str = ""
    company: str | None = None
    category: str | None = None      # super dream | dream core | dream | regular | ppo
    kind: str | None = None          # internship | offer | placement | ppo
    programs: list = field(default_factory=list)
    batch: int | None = None
    event: str | None = None
    dates: list = field(default_factory=list)   # ISO dates found in the subject
    time: str | None = None
    modifiers: list = field(default_factory=list)
    postponed: bool = False
    needs_llm: bool = False


def clean_subject(subject: str):
    s = re.sub(r"\s+", " ", subject or "").strip()
    s = re.sub(r"^[^\w(]+", "", s)          # emoji / zero-width junk
    mods = []
    while True:
        m = _MOD.match(s)
        if not m:
            break
        mods.append(re.sub(r"[\s\-]+", "", m.group(1).lower()))
        s = s[m.end():]
    return s.strip(), mods


def parse_dates(text: str, default_year: int):
    out = []
    spans = []
    for m in _DATE_NUM.finditer(text):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
        if 1 <= d <= 31 and 1 <= mo <= 12:
            out.append((m.start(), f"{y:04d}-{mo:02d}-{d:02d}"))
            spans.append(m.span())
    for m in _DATE_TXT.finditer(text):
        if any(a <= m.start() < b for a, b in spans):
            continue
        y = m.group(3)
        y = (2000 + int(y) if len(y) == 2 else int(y)) if y else default_year
        out.append((m.start(), f"{y:04d}-{MONTHS[m.group(2).lower()[:3]]:02d}-{int(m.group(1)):02d}"))
    return [d for _, d in sorted(out)]


def parse_time(text: str):
    m = _TIME.search(text)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
    if h > 12:
        return None
    h = h % 12 + (12 if ap == "pm" else 0)
    return f"{h:02d}:{mi:02d}"


def _tidy(name: str | None):
    if not name:
        return None
    name = re.sub(r"\b(online|virtual)\s*$", "", name.strip(" -–:!.,|/&"), flags=re.I)
    name = name.strip(" -–:!.,|/&")
    return name or None


def _company_before(regex, text):
    m = regex.search(text)
    return _tidy(text[:m.start()]) if m else None


_SEP = re.compile(r"\s[-–]\s|\s?:\s|\s\|")


def _registration_company(body: str):
    ends = [m.start() for m in (_CAT_CUT.search(body), _SEP.search(body)) if m]
    return _tidy(body[:min(ends)]) if ends else _tidy(body)


def _programs(s: str):
    return [k for k, rx in PROGRAMS.items() if re.search(rx, s, re.I)]


def _category(s: str):
    sl = s.lower()
    for key, rx in (("super dream", r"super\s+dream"), ("dream core", r"dream\s+core"),
                    ("dream", r"\bdream\b"), ("ppo", r"\bppo\b"), ("regular", r"\bregular\b")):
        if re.search(rx, sl):
            return key
    return None


def _kind(s: str):
    sl = s.lower()
    for key, rx in (("ppo", r"\bppo\b"), ("internship", r"internship"), ("placement", r"placement"),
                    ("offer", r"\boffer\b|full[- ]?time")):
        if re.search(rx, sl):
            return key
    return None


def sort_mail(sender: str, subject: str, mail_year: int = 2026, my_batch: int | None = None,
              my_programs=("btech",)) -> Sorted:
    if not SENDER_RE.search(sender or ""):
        return Sorted(IGNORE, "not from the placement cell")
    s, mods = clean_subject(subject)
    sl = s.lower()
    r = Sorted(NOTICE, modifiers=mods, postponed="postponed" in sl)
    m = re.search(r"(20\d\d)\s*batch|batch\s*(?:of)?\s*[-–:]?\s*(20\d\d)", sl)
    if m:
        r.batch = int(m.group(1) or m.group(2))
    r.programs = _programs(s)
    r.category, r.kind = _category(s), _kind(s)

    if r.batch and my_batch and r.batch != my_batch:
        r.cls, r.reason = IGNORE, f"{r.batch} batch, not {my_batch}"
        return r

    if sl.startswith("congratulations"):
        r.cls = SELECTION
        body = re.sub(r"^congratulations[\s!:.]*", "", s, flags=re.I)
        m = _CAT_CUT.search(body)
        r.company = _tidy(body[:m.start()] if m else body)
        return r
    if "shortlist" in sl:
        r.cls = SHORTLIST
        r.company = _tidy(re.split(r"next\s+round|interview|shortlist|kind attention", s, maxsplit=1, flags=re.I)[0]) \
            or _tidy(re.sub(r"^kind attention[\s!:.]*", "", s, flags=re.I).split(" ")[0])
        return r
    ev = next((n for n, rx in EVENTS if re.search(rx, sl)), None)
    if ev and re.search(r"schedul|assessments?\s+on|postponed", sl):
        r.cls, r.event = SCHEDULE, ev
        r.company = _company_before(_EVENT_CUT, s)
        r.dates, r.time = parse_dates(s, mail_year), parse_time(s)
        return r
    if PROMO_RE.search(sl):
        r.cls, r.reason = PROMO, "contest / webinar / promo"
        return r
    if NOTICE_RE.search(sl):
        r.reason = "CDC notice / policy"
    elif REG_RE.search(sl):
        r.cls = REGISTRATION
        body = re.sub(r"^kind attention[\s!:.]*", "", s, flags=re.I)
        r.company = _registration_company(body)
        r.dates = parse_dates(s, mail_year)
        if r.programs and not set(r.programs) & set(my_programs):
            r.cls, r.reason = IGNORE, "for another programme: " + "/".join(r.programs)
        else:
            r.needs_llm = True
        return r
    r.reason = "other CDC announcement"
    if r.programs and not set(r.programs) & set(my_programs):
        r.cls, r.reason = IGNORE, "for another programme: " + "/".join(r.programs)
    return r


# ---------------------------------------------------------------- body helpers
# Neo IDs look like Y1A4K4M2: letter,digit repeated 4 times. They appear one-per-line in mail
# bodies and as a cell in shortlist spreadsheets, so match the token anywhere.
NEO_RE = re.compile(r"(?<![A-Za-z0-9])((?:[A-Z]\d){4})(?![A-Za-z0-9])")


def neo_ids(body: str) -> set:
    """Neo IDs present in a selection / shortlist mail (body text or spreadsheet attachment)."""
    return set(NEO_RE.findall(body or ""))


def on_list(body: str, my_neo: str | None, reg_no: str | None = None):
    """True / False if the mail is a list and I am / am not on it; None if it is not a list."""
    ids = neo_ids(body)
    if reg_no and reg_no.upper() in (body or "").upper():
        return True
    if not ids:
        return None
    return bool(my_neo) and my_neo.upper() in ids
