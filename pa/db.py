"""SQLite storage: mails, drives, events and an action log."""
import json
import os
import re
import sqlite3
from pathlib import Path

from .config import DATA_DIR

DB_PATH = Path(os.environ.get("PA_DB") or DATA_DIR / "placement.db")   # PA_DB: use another file (tests)

SCHEMA = """
CREATE TABLE IF NOT EXISTS mails(
  msgid TEXT PRIMARY KEY, sender TEXT, subject TEXT, date TEXT, body TEXT,
  source TEXT DEFAULT 'mail', state TEXT DEFAULT 'new'  -- new|skipped|done|failed
);
CREATE TABLE IF NOT EXISTS drives(
  id INTEGER PRIMARY KEY AUTOINCREMENT, msgid TEXT, key TEXT UNIQUE,
  company TEXT, role TEXT, deadline TEXT, data TEXT, verdict TEXT, reasons TEXT,
  status TEXT DEFAULT 'new',  -- new|notified|approved|applied|skipped
  created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, msgid TEXT, key TEXT UNIQUE, company TEXT, kind TEXT,
  when_text TEXT, summary TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, announced INTEGER DEFAULT 0, mine INTEGER
);
CREATE TABLE IF NOT EXISTS answers(          -- remembered form answers, keyed by normalised question
  key TEXT PRIMARY KEY, label TEXT, value TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, drive_id INTEGER, kind TEXT, detail TEXT,
  ts TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(events)")}
    for col, ddl in (("announced", "INTEGER DEFAULT 0"), ("mine", "INTEGER")):
        if col not in cols:                      # database created by an older version
            con.execute(f"ALTER TABLE events ADD COLUMN {col} {ddl}")
            con.commit()
    return con


def kv_get(k, default=None):
    with connect() as con:
        r = con.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def kv_set(k, v):
    with connect() as con:
        con.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def add_mail(msgid, sender, subject, date, body, source="mail") -> bool:
    """Returns True if the mail is new."""
    with connect() as con:
        cur = con.execute(
            "INSERT OR IGNORE INTO mails(msgid,sender,subject,date,body,source) VALUES(?,?,?,?,?,?)",
            (msgid, sender, subject, date, body, source),
        )
        return cur.rowcount == 1


def mails_in_state(state):
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM mails WHERE state=? ORDER BY rowid", (state,))]


def set_mail_state(msgid, state):
    with connect() as con:
        con.execute("UPDATE mails SET state=? WHERE msgid=?", (state, msgid))


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def save_drive(msgid, data: dict, verdict: str, reasons: list):
    """Insert a drive, or update it if the same company+role was already seen
    (reminder mails). Returns (drive_id, is_new)."""
    key = f"{_norm(data.get('company'))}|{_norm(data.get('role'))}"
    with connect() as con:
        row = con.execute("SELECT id FROM drives WHERE key=?", (key,)).fetchone()
        if row:
            con.execute(
                "UPDATE drives SET data=?, verdict=?, reasons=?, deadline=? WHERE id=?",
                (json.dumps(data), verdict, json.dumps(reasons), data.get("deadline"), row["id"]),
            )
            return row["id"], False
        cur = con.execute(
            "INSERT INTO drives(msgid,key,company,role,deadline,data,verdict,reasons) VALUES(?,?,?,?,?,?,?,?)",
            (msgid, key, data.get("company"), data.get("role"), data.get("deadline"),
             json.dumps(data), verdict, json.dumps(reasons)),
        )
        return cur.lastrowid, True


def _drive(r):
    if not r:
        return None
    d = dict(r)
    d["data"] = json.loads(d["data"])
    d["reasons"] = json.loads(d["reasons"])
    return d


def get_drive(drive_id):
    with connect() as con:
        return _drive(con.execute("SELECT * FROM drives WHERE id=?", (drive_id,)).fetchone())


def list_drives(statuses=None):
    with connect() as con:
        rows = con.execute("SELECT * FROM drives ORDER BY id DESC").fetchall()
    out = [_drive(r) for r in rows]
    return [d for d in out if not statuses or d["status"] in statuses]


def set_status(drive_id, status):
    with connect() as con:
        con.execute("UPDATE drives SET status=? WHERE id=?", (status, drive_id))


def add_event(msgid, company, kind, when_text, summary, key=None, mine=None) -> int:
    """Store an event; returns its id, or 0 if the same event (same key) was already recorded."""
    key = key or f"{msgid}|{kind}"
    with connect() as con:
        cur = con.execute(
            "INSERT OR IGNORE INTO events(msgid,key,company,kind,when_text,summary,mine) VALUES(?,?,?,?,?,?,?)",
            (msgid, key, company, kind, when_text, summary, None if mine is None else int(bool(mine))),
        )
        return cur.lastrowid if cur.rowcount == 1 else 0


def mark_event_announced(event_id):
    with connect() as con:
        con.execute("UPDATE events SET announced=1 WHERE id=?", (event_id,))


def unannounced_events():
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM events WHERE announced=0 ORDER BY id")]


# ---------------------------------------------------------------- remembered answers
def label_key(label: str) -> str:
    s = re.sub(r"\(.*?\)", " ", (label or "").lower())
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def answer_get(label):
    with connect() as con:
        r = con.execute("SELECT value FROM answers WHERE key=?", (label_key(label),)).fetchone()
    return json.loads(r["value"]) if r else None


def answer_set(label, value):
    key = label_key(label)
    if key:
        with connect() as con:
            con.execute("INSERT INTO answers(key,label,value) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                        "value=excluded.value, label=excluded.label, updated=CURRENT_TIMESTAMP",
                        (key, label, json.dumps(value)))


def answers_list():
    with connect() as con:
        return [{"key": r["key"], "label": r["label"], "value": json.loads(r["value"])}
                for r in con.execute("SELECT * FROM answers ORDER BY updated DESC")]


def answer_forget(which: str) -> int:
    """which: 'all' or a 1-based index into answers_list(). Returns how many were removed."""
    items = answers_list()
    keys = [i["key"] for i in items] if which == "all" else (
        [items[int(which) - 1]["key"]] if which.isdigit() and 1 <= int(which) <= len(items) else [])
    with connect() as con:
        for k in keys:
            con.execute("DELETE FROM answers WHERE key=?", (k,))
    return len(keys)


def find_drive_by_company(name):
    n = _norm(name)
    if not n:
        return None
    for d in list_drives():
        c = _norm(d["company"])
        if c and (n in c or c in n):
            return d
    return None


def log_action(drive_id, kind, detail=""):
    with connect() as con:
        con.execute("INSERT INTO actions(drive_id,kind,detail) VALUES(?,?,?)", (drive_id, kind, detail))


def action_exists(drive_id, kind) -> bool:
    with connect() as con:
        return con.execute("SELECT 1 FROM actions WHERE drive_id=? AND kind=?", (drive_id, kind)).fetchone() is not None
