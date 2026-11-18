"""Read-only Gmail access over IMAP (works with an app password)."""
import email
import imaplib
import re
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from html.parser import HTMLParser

from . import config, db

KEYWORDS = [
    "placement", "recruit", "drive", "campus", "hiring", "shortlist", "eligib", "ctc", "lpa",
    "internship", "intern ", "off-campus", "pre-placement", "ppo", "online test", "aptitude",
    "coding test", "interview", "registration", "register", "apply", "job", "opening",
    "offer letter", "dream", "super dream", "tpo", "career",
]


def looks_placement(subject: str, body: str) -> bool:
    hay = f"{subject}\n{body[:3000]}".lower()
    return sum(k in hay for k in KEYWORDS) >= 2


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip, self.href = [], 0, None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "a":
            self.href = dict(attrs).get("href")
        elif tag in ("br", "p", "div", "tr", "li"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.href:
            if self.href.startswith("http"):
                self.out.append(f" [{self.href}] ")
            self.href = None

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", "".join(p.out))).strip()


def _hdr(v):
    return str(make_header(decode_header(v or ""))).strip()


MAX_ATTACH_TEXT = 30000


def attachment_text(name: str, data: bytes) -> str:
    """Text of spreadsheet attachments (shortlists are usually .xlsx). Other types: empty."""
    low = name.lower()
    try:
        if low.endswith((".xlsx", ".xlsm")):
            import io
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            rows = []
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    cells = [str(c).strip() for c in row if c not in (None, "")]
                    if cells:
                        rows.append(" | ".join(cells))
            return "\n".join(rows)[:MAX_ATTACH_TEXT]
        if low.endswith(".csv"):
            return data.decode("utf-8", errors="replace")[:MAX_ATTACH_TEXT]
    except Exception:
        return ""
    return ""


def parse_message(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw)
    plain, html, attachments, attach_text = [], [], [], []
    for part in msg.walk():
        ctype = part.get_content_type()
        fname = part.get_filename()
        if fname:
            attachments.append(_hdr(fname))
            txt = attachment_text(_hdr(fname), part.get_payload(decode=True) or b"")
            if txt:
                attach_text.append(f"[Attachment text: {_hdr(fname)}]\n{txt}")
            continue
        if ctype in ("text/plain", "text/html"):
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            (plain if ctype == "text/plain" else html).append(text)
    body = "\n".join(plain).strip() or html_to_text("\n".join(html))
    if attachments:
        body += "\n\n[Attachments: " + ", ".join(attachments) + "]"
    if attach_text:
        body += "\n\n" + "\n\n".join(attach_text)
    return {
        "msgid": (msg.get("Message-ID") or "").strip() or f"nomid-{hash(raw)}",
        "sender": _hdr(msg.get("From")),
        "subject": _hdr(msg.get("Subject")),
        "date": _hdr(msg.get("Date")),
        "body": body,
    }


def _open():
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(config.GMAIL_USER, config.GMAIL_APP_PASSWORD.replace(" ", ""))
    imap.select("INBOX", readonly=True)
    return imap


def fetch_raw(uids, retries=4):
    """Yield (uid, raw bytes) for each uid, reconnecting if Gmail drops the connection."""
    imap = None
    for uid in uids:
        for attempt in range(retries):
            try:
                imap = imap or _open()
                typ, parts = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                if typ == "OK" and parts and isinstance(parts[0], tuple):
                    yield uid, parts[0][1]
                break
            except (imaplib.IMAP4.abort, imaplib.IMAP4.error, OSError):
                try:
                    imap and imap.logout()
                except Exception:
                    pass
                imap = None
                if attempt == retries - 1:
                    raise
    try:
        imap and imap.logout()
    except Exception:
        pass


def fetch_new(limit=200) -> int:
    """Download mails newer than the last seen UID into the DB. Returns count of new mails."""
    if not (config.GMAIL_USER and config.GMAIL_APP_PASSWORD):
        raise RuntimeError("GMAIL_USER / GMAIL_APP_PASSWORD not set")
    imap = _open()
    try:
        last_uid = db.kv_get("last_uid")
        if last_uid:
            typ, data = imap.uid("SEARCH", None, f"UID {int(last_uid) + 1}:*")
        else:
            since = (datetime.now() - timedelta(days=config.LOOKBACK_DAYS)).strftime("%d-%b-%Y")
            typ, data = imap.uid("SEARCH", None, "SINCE", since)
        uids = [int(u) for u in (data[0] or b"").split()]
        uids = [u for u in uids if not last_uid or u > int(last_uid)][-limit:]
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    new = 0
    for uid, raw in fetch_raw(uids):
        m = parse_message(raw)
        if db.add_mail(m["msgid"], m["sender"], m["subject"], m["date"], m["body"]):
            new += 1
        db.kv_set("last_uid", uid)
    return new
