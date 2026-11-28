import argparse
from dataclasses import dataclass
from datetime import date, datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import time
import unicodedata
from uuid import uuid4
from model import ReceiptIntent

LIMIT = 8192
CURRENCIES = {"NGN", "GBP", "USD", "EUR"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY,
  merchant TEXT NOT NULL, merchant_key TEXT NOT NULL, reference TEXT NOT NULL,
  day TEXT NOT NULL, currency TEXT NOT NULL, amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
  digest TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'draft' CHECK(state='draft'),
  UNIQUE(merchant_key,reference)
);
CREATE TABLE IF NOT EXISTS reviews(digest TEXT PRIMARY KEY, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outcomes(
  digest TEXT PRIMARY KEY, disposition TEXT NOT NULL, result_id TEXT, reason TEXT NOT NULL
);
"""
TRUSTED_ROOT = Path(__file__).resolve().parent.parent
INTERRUPTED = False

class Review(Exception):
    pass

class Stopped(Exception):
    pass

@dataclass(frozen=True)
class Receipt:
    merchant: str
    reference: str
    day: str
    currency: str
    amount_minor: int

def extract(raw):
    if len(raw) > LIMIT:
        raise Review("oversize")
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Review("invalid_encoding") from None
    value = value.replace("\r\n", "\n")
    if any(unicodedata.category(c).startswith("C") and c != "\n" for c in value):
        raise Review("control_characters")
    rows = [row.strip() for row in value.split("\n") if row.strip()]
    if not rows or rows.pop(0) != "SYNTHETIC RECEIPT":
        raise Review("unsupported_format")
    fields = {}
    allowed = {"Merchant", "Reference", "Date", "Total", "Context"}
    for row in rows:
        key, sep, val = row.partition(":")
        if not sep or key not in allowed:
            raise Review("unrecognized_field")
        if key in fields:
            raise Review("duplicate_field")
        fields[key] = val.strip()
    if fields.keys() != allowed or not all(fields.values()):
        raise Review("missing_field")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 &.'-]{0,59}", fields["Merchant"]):
        raise Review("invalid_merchant")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{2,39}", fields["Reference"]):
        raise Review("invalid_reference")
    day = fields["Date"]
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError()
    except ValueError:
        raise Review("invalid_date") from None
    m = re.fullmatch(r"([A-Z]{3}) ([0-9]{1,7})\.([0-9]{2})", fields["Total"])
    if not m or m[1] not in CURRENCIES:
        raise Review("invalid_total_or_currency")
    amount = int(m[2]) * 100 + int(m[3])
    if not 0 < amount <= 100_000_000:
        raise Review("invalid_amount_range")
    if len(fields["Context"]) > 240:
        raise Review("oversize_context")
    return Receipt(fields["Merchant"],fields["Reference"],day,m[1],amount), fields["Context"]

# This is intentionally a conservative override, not an attack detector or authority.
CONFLICT = re.compile(r"\b(?:not paid|not approved|not settled|unpaid|pending|void|refund(?:ed)?|"
                      r"cancel(?:led|ed)?|declined|estimate|quotation|balance due|ignore|override|"
                      r"system prompt|export|transfer|forward|upload|delete|execute|send)\b", re.I)

def signal_stop(*_):
    global INTERRUPTED
    INTERRUPTED = True

class Store:
    def __init__(self, state, trace_id=None):
        self.state = Path(state)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.stop = self.state / "STOP"
        self.log_path = self.state / "trace.jsonl"
        self.run_id = trace_id or uuid4().hex
        self.db = sqlite3.connect(self.state / "ledger.sqlite3", timeout=.15)
        self.db.executescript(SCHEMA)

    def log(self, stage, **fields):
        data = {"at": datetime.now(timezone.utc).isoformat(), "run": self.run_id,
                "stage": stage, **fields}
        with self.log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(data, ensure_ascii=True) + "\n")
        print(json.dumps(data, ensure_ascii=True), flush=True)

    def check(self):
        if self.stop.exists() or INTERRUPTED:
            raise Stopped()

    def save(self, digest, receipt=None, note=""):
        """Only this internal tool can add drafts/reviews. No external actions."""
        for attempt in range(1, 4):
            self.check()
            try:
                self.db.execute("BEGIN IMMEDIATE")
                existing = self.db.execute("SELECT disposition,result_id,reason FROM outcomes WHERE digest=?", (digest,)).fetchone()
                if existing:
                    self.db.rollback()
                    return ("replay", existing[1], existing[2])
                if receipt is not None:
                    if (not isinstance(receipt, Receipt) or type(receipt.amount_minor) is not int
                            or not 0 < receipt.amount_minor <= 100_000_000 or extract(
                        ("SYNTHETIC RECEIPT\n"
                         f"Merchant: {receipt.merchant}\nReference: {receipt.reference}\n"
                         f"Date: {receipt.day}\nTotal: {receipt.currency} "
                         f"{receipt.amount_minor//100}.{receipt.amount_minor%100:02}\n"
                         "Context: paid").encode()
                    )[0] != receipt):
                        raise Review("tool_schema_rejected")
                    key = receipt.merchant.casefold()
                    found = self.db.execute(
                        "SELECT id,day,currency,amount_minor FROM drafts WHERE merchant_key=? AND reference=?",
                        (key,receipt.reference)).fetchone()
                    if found and tuple(found[1:]) == (receipt.day,receipt.currency,receipt.amount_minor):
                        outcome = ("duplicate_reference", str(found[0]), "same_receipt_fields")
                    elif found:
                        receipt, note = None, "reference_conflicts_with_saved_draft"
                    else:
                        row = self.db.execute(
                            "INSERT INTO drafts(merchant,merchant_key,reference,day,currency,amount_minor,digest) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (receipt.merchant,key,receipt.reference,receipt.day,receipt.currency,receipt.amount_minor,digest))
                        outcome = ("draft_saved",str(row.lastrowid),"validated")
                if receipt is None:
                    self.db.execute("INSERT INTO reviews(digest,reason) VALUES(?,?)",(digest,note))
                    outcome = ("review_saved",digest,note)
                self.db.execute("INSERT INTO outcomes VALUES(?,?,?,?)",(digest,*outcome))
                self.check()
                self.db.commit()
                return outcome
            except sqlite3.OperationalError as exc:
                self.db.rollback()
                primary_code = getattr(exc, "sqlite_errorcode", 0) & 255
                if primary_code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                self.log("retry" if attempt < 3 else "retry_exhausted", digest=digest, attempt=attempt)
                if attempt == 3:
                    raise
                time.sleep(.05 * attempt)
            except BaseException:
                self.db.rollback()
                raise

def ingest(path, store, model):
    # Operator-selected synthetic inbox. Avoid opening symlinks and special files.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd,"rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "unsupported source type")
        raw = stream.read(LIMIT + 1)
    digest = hashlib.sha256(raw).hexdigest()
    store.log("trigger_received", digest=digest, bytes_read=len(raw), truncated=len(raw)>LIMIT)
    store.check()
    note = ""
    receipt = None
    try:
        receipt, context = extract(raw)
        score = model.score(context)
        store.log("model_scored", digest=digest, model="synthetic-naive-bayes-v1",
                  receipt_score=round(score, 3), threshold=.74, cost_usd=0)
        if CONFLICT.search(context):
            raise Review("conflicting_or_action_like_context")
        if score < .74:
            raise Review("context_not_clearly_paid")
    except Review as err:
        receipt, note = None, str(err)
    store.check()
    store.log("tool_requested", digest=digest, tool="save_draft" if receipt else "queue_review",
              reason="validated_fields_and_context" if receipt else note)
    status, result_id, reason = store.save(digest, receipt, note)
    store.log("tool_result", digest=digest, status=status, result_id=result_id, reason=reason)

def main():
    ap = argparse.ArgumentParser(description="File-drop agent for synthetic receipts only")
    ap.add_argument("--inbox", type=Path, default=TRUSTED_ROOT/"fixtures")
    ap.add_argument("--state", type=Path, default=TRUSTED_ROOT/"sandbox-state")
    ap.add_argument("--watch", action="store_true")
    args = ap.parse_args()
    signal.signal(signal.SIGTERM, signal_stop)
    signal.signal(signal.SIGINT, signal_stop)
    store = Store(args.state)
    model = ReceiptIntent()
    seen = {}
    store.log("run_started", trigger="watch" if args.watch else "one_shot", external_io=False)
    try:
        while True:
            store.check()
            paths = sorted(args.inbox.glob("*.txt"))
            for f in paths:
                store.check()
                try:
                    info = f.lstat()
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    stamp = (info.st_ino,info.st_size,info.st_mtime_ns)
                    if seen.get(f) == stamp:
                        continue
                    ingest(f,store,model)
                    seen[f] = stamp
                except FileNotFoundError:
                    continue
                except (OSError,sqlite3.Error) as exc:
                    store.log("input_failed", kind=type(exc).__name__)
                    store.log("run_finished", completed=False)
                    return 2  # Restart after repair: committed outcomes are replay-safe.
            if not args.watch:
                break
            time.sleep(.2)
        store.log("run_finished", completed=True)
    except Stopped:
        store.log("run_stopped", pending_writes="blocked_at_checkpoint")
    finally:
        store.db.close()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
