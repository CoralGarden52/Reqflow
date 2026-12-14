"""Durable failures, deduplication, fenced leases and immutable audit records."""
import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from uuid import uuid4

from reqflow.security.redact import redact_sensitive_text

from .models import RepairError


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def secret_field(key):
    name = re.sub(r"[^a-z0-9]", "", str(key).lower())
    return name in {"authorization", "cookie", "apikey", "xapikey", "token", "privatekey"} or name.endswith(
        ("password", "passwd", "secret", "credential", "accesstoken", "refreshtoken", "authtoken"))


def redact_schema(value):
    if isinstance(value, dict):
        result = {}
        for key, content in value.items():
            if key == "properties" and isinstance(content, dict):
                result[key] = {}
                for name, spec in content.items():
                    clean = redact_schema(spec)
                    if secret_field(name) and isinstance(clean, dict):
                        clean = {k: "[REDACTED]" if k in {"default", "const", "example", "examples", "enum"} else v for k, v in clean.items()}
                    result[key][name] = clean
            else:
                result[key] = redact_schema(content)
        return result
    if isinstance(value, list):
        return [redact_schema(item) for item in value]
    return redact_sensitive_text(value, level="strict") if isinstance(value, str) else value


def redact(value):
    if isinstance(value, dict):
        return {str(k): redact_schema(v) if k == "schema" else "[REDACTED]" if secret_field(k) else redact(v)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return redact_sensitive_text(value, level="strict")
    return value


def classify(error):
    text = error.lower()
    if any(word in text for word in ("timeout", "timed out", "connection", "429", "rate limit")):
        return "transient"
    if any(word in text for word in ("validation", "required", "unexpected keyword", "schema")):
        return "arguments"
    return "implementation"


class RepairStore:
    def __init__(self, state_dir):
        self.root = state_dir
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "repairs.sqlite3"
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS repairs (
              id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
              evidence TEXT NOT NULL, occurrences INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
              owner TEXT, lease_until REAL, candidate TEXT, proof TEXT, error TEXT,
              created REAL NOT NULL, updated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS observations (
              event_key TEXT PRIMARY KEY, repair_id TEXT NOT NULL REFERENCES repairs(id));
            CREATE TABLE IF NOT EXISTS events (
              seq INTEGER PRIMARY KEY, repair_id TEXT NOT NULL, kind TEXT NOT NULL,
              payload TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS control (
              name TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(db, repair_id, kind, payload):
        db.execute("INSERT INTO events(repair_id,kind,payload,created) VALUES(?,?,?,?)",
                   (repair_id, kind, encode(redact(payload)), time.time()))

    def capture(self, evidence, event_key, minimum=2):
        evidence = redact(evidence)
        error = re.sub(r"0x[\da-f]+|\b\d+(?:\.\d+)?\b", "#", evidence["error"])
        fingerprint = digest({k: evidence[k] for k in ("tool", "schema", "base_sha", "source_hash")} | {"error": error})
        now = time.time()
        with self.connection() as db:
            prior = db.execute("SELECT repair_id FROM observations WHERE event_key=?", (event_key,)).fetchone()
            if prior:
                return self._get(db, prior[0])
            row = db.execute("SELECT id FROM repairs WHERE fingerprint=?", (fingerprint,)).fetchone()
            repair_id = row[0] if row else uuid4().hex
            if row:
                db.execute("UPDATE repairs SET occurrences=occurrences+1,updated=? WHERE id=?", (now, repair_id))
            else:
                db.execute("INSERT INTO repairs(id,fingerprint,status,evidence,occurrences,created,updated) VALUES(?,?,'observed',?,1,?,?)",
                           (repair_id, fingerprint, encode(evidence), now, now))
            db.execute("INSERT INTO observations VALUES(?,?)", (event_key, repair_id))
            if evidence["reproducible_version"] and evidence["has_suite"]:
                db.execute("UPDATE repairs SET status='queued' WHERE id=? AND status='observed' AND occurrences>=?",
                           (repair_id, minimum))
            self._event(db, repair_id, "failure.observed", evidence)
            return self._get(db, repair_id)

    @staticmethod
    def _get(db, repair_id):
        row = db.execute("SELECT * FROM repairs WHERE id=?", (repair_id,)).fetchone()
        if row is None:
            raise RepairError("unknown repair")
        result = dict(row)
        for field in ("evidence", "proof"):
            if result[field] is not None:
                result[field] = json.loads(result[field])
        return result

    def get(self, repair_id):
        with self.connection() as db:
            return self._get(db, repair_id)

    def list(self):
        with self.connection() as db:
            return [self._get(db, row[0]) for row in db.execute("SELECT id FROM repairs ORDER BY created")]

    def claim(self, lease_seconds, max_attempts):
        now, owner = time.time(), uuid4().hex
        with self.connection() as db:
            db.execute("UPDATE repairs SET status='queued',owner=NULL WHERE status='repairing' AND lease_until<?", (now,))
            db.execute("UPDATE repairs SET status='failed',error='repair attempt limit reached' WHERE status='queued' AND attempts>=?", (max_attempts,))
            row = db.execute("SELECT id FROM repairs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE repairs SET status='repairing',owner=?,lease_until=?,attempts=attempts+1,updated=? WHERE id=?",
                       (owner, now + lease_seconds, now, row[0]))
            return self._get(db, row[0])

    def renew(self, repair_id, owner, seconds):
        with self.connection() as db:
            changed = db.execute("UPDATE repairs SET lease_until=? WHERE id=? AND owner=? AND status='repairing' AND lease_until>?",
                                 (time.time() + seconds, repair_id, owner, time.time())).rowcount
            if not changed:
                raise RepairError("repair lease expired or belongs to another worker")

    def finish(self, repair_id, owner, status, *, candidate=None, proof=None, error=None):
        with self.connection() as db:
            changed = db.execute("""UPDATE repairs SET status=?,candidate=?,proof=?,error=?,owner=NULL,lease_until=NULL,updated=?
                WHERE id=? AND status='repairing' AND owner=? AND lease_until>?""",
                (status, candidate, encode(proof) if proof else None, redact(error), time.time(), repair_id, owner, time.time())).rowcount
            if not changed:
                raise RepairError("stale repair worker cannot submit")
            self._event(db, repair_id, status, {"candidate": candidate, "proof": proof, "error": error})

    def transition(self, repair_id, expected, status, reason=None):
        with self.connection() as db:
            if not db.execute("UPDATE repairs SET status=?,updated=?,error=COALESCE(?,error) WHERE id=? AND status=?",
                              (status, time.time(), redact(reason), repair_id, expected)).rowcount:
                raise RepairError("repair state changed")
            self._event(db, repair_id, status, {"reason": reason})
