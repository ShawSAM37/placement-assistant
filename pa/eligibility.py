"""Deterministic eligibility check. The LLM extracts rules; this code applies them."""
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from . import config

ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK, EXPIRED = "ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK", "EXPIRED"
OPEN_TO_ALL = {"all", "any", "all branches", "all streams", "all departments"}


@dataclass
class Profile:
    name: str = ""
    reg_no: str = ""
    neo_id: str = ""
    email: str = ""
    phone: str = ""
    branch_aliases: list = field(default_factory=list)
    grad_year: int | None = None
    cgpa: float | None = None
    tenth_percent: float | None = None
    twelfth_percent: float | None = None
    current_backlogs: int | None = None   # None = not provided -> treated as unknown
    resume_path: str = ""
    extra: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)


def load_profile(path: Path | None = None) -> Profile:
    path = Path(path or config.PROFILE_PATH)
    if not path.exists():
        raise FileNotFoundError(f"{path} not found - copy profile.example.yaml to profile.yaml and fill it in")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    known = {k: raw[k] for k in Profile.__dataclass_fields__ if k in raw and k not in ("raw", "extra")}
    return Profile(**known, extra=raw.get("extra") or {}, raw=raw)


def parse_dt(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(str(s).strip(), fmt)
            return dt.replace(hour=23, minute=59) if fmt == "%Y-%m-%d" else dt
        except ValueError:
            pass
    return None


# A branch listed for another programme ("M.Tech CSE", "MBA") is not a match for a B.Tech student,
# even though it contains "CSE".
OTHER_PROGRAMME_RE = re.compile(r"\bm\.?\s?tech\b|\bmba\b|\bm\.?\s?sc\b|\bmca\b|\bbba\b|\bb\.?\s?com\b|"
                                r"\bph\.?\s?d\b|\bpost[- ]?graduate\b", re.I)
MY_PROGRAMME_RE = re.compile(r"\bb\.?\s?tech\b|\bb\.?\s?e\b|\bunder[- ]?graduate\b", re.I)


def _branch_ok(listed, aliases):
    listed = [b for b in listed if not (OTHER_PROGRAMME_RE.search(b) and not MY_PROGRAMME_RE.search(b))]
    listed_l = [b.lower().strip() for b in listed]
    if any(b in OPEN_TO_ALL or b.startswith("all ") for b in listed_l):
        return True
    for a in (x.lower().strip() for x in aliases if x):
        for b in listed_l:
            if a == b or a in b or b in a:
                return True
    return False


def check(drive: dict, p: Profile, now: datetime | None = None):
    """Returns (verdict, reasons). Each reason is (status, text); status is
    'pass' | 'fail' | 'unknown'."""
    now = now or datetime.now()
    r = []
    dl = parse_dt(drive.get("deadline"))
    if dl and dl < now:
        r.append(("fail", f"Deadline passed ({drive['deadline']})"))

    def num_rule(label, need, have, unit=""):
        if need is None:
            return
        if have is None:
            r.append(("unknown", f"{label}: needs {need}{unit}, but your profile has no value"))
        elif have >= need:
            r.append(("pass", f"{label} {have}{unit} >= {need}{unit}"))
        else:
            r.append(("fail", f"{label} {have}{unit} < required {need}{unit}"))

    num_rule("CGPA", drive.get("min_cgpa"), p.cgpa)
    num_rule("10th", drive.get("min_10th"), p.tenth_percent, "%")
    num_rule("12th", drive.get("min_12th"), p.twelfth_percent, "%")

    if drive.get("branches"):
        shown = ", ".join(drive["branches"])
        if _branch_ok(drive["branches"], p.branch_aliases):
            r.append(("pass", f"Branch OK ({shown})"))
        else:
            r.append(("fail", f"Your branch is not in: {shown}"))

    mb = drive.get("max_current_backlogs")
    if mb is not None:
        if p.current_backlogs is None:
            r.append(("unknown", f"Backlogs: mail allows {mb}, but your profile has no value"))
        elif p.current_backlogs <= mb:
            r.append(("pass", f"Backlogs {p.current_backlogs} <= allowed {mb}"))
        else:
            r.append(("fail", f"Backlogs {p.current_backlogs} > allowed {mb}"))

    gy = drive.get("grad_year")
    if gy is not None and p.grad_year is not None:
        r.append(("pass", f"Batch {gy} matches") if int(gy) == int(p.grad_year)
                 else ("fail", f"Batch {gy} required, you are {p.grad_year}"))

    stated = [x for x in r if x[0] != "unknown"]
    if drive.get("other_conditions"):
        r.append(("unknown", f"Other conditions: {drive['other_conditions']}"))

    if any(s == "fail" for s, _ in r):
        verdict = EXPIRED if (dl and dl < now and not any(
            s == "fail" and not t.startswith("Deadline") for s, t in r)) else NOT_ELIGIBLE
    elif not stated:
        r.append(("unknown", "No eligibility criteria found in the mail"))
        verdict = NEEDS_CHECK
    elif any(s == "unknown" for s, _ in r):
        verdict = NEEDS_CHECK
    else:
        verdict = ELIGIBLE
    return verdict, r
