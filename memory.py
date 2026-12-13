"""Долговременная память: факты и фрагменты файлов в SQLite (FTS5), статусы проверки, сроки годности, карантин."""
import os, re, json, math, time, hashlib, sqlite3, threading

DAY = 86400.0
TTL_DAYS = {"weather": 0.25, "price": 3, "news": 7, "event": 30, "version": 60, "role": 180,
            "general": 365, "definition": 3650, "user": None, "file": None}
ACTIVE = ("verified", "unverified", "disputed")


def norm_text(t):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", t.lower())).strip()


def decide(votes, ratio=0.75, min_votes=2):
    """votes: {сайт: correct|incorrect|outdated|uncertain} -> (статус, счётчики)."""
    vals = [v for v in votes.values() if v in ("correct", "incorrect", "outdated")]
    c, i, o = vals.count("correct"), vals.count("incorrect"), vals.count("outdated")
    counts = {"correct": c, "incorrect": i, "outdated": o, "n": len(vals)}
    if len(vals) < min_votes:
        return "unverified", counts
    need = math.ceil(ratio * len(vals))
    if i + o >= need:
        return ("refuted" if i >= o else "stale"), counts
    if c >= need:
        return "verified", counts
    return "disputed", counts


def fts_query(q):
    parts = []
    for t in re.findall(r"\w+", q.lower()):
        if len(t) <= 2:
            continue
        if len(t) >= 6:
            t = t[:len(t) - 2]
        parts.append(f'"{t}"*')
    return " OR ".join(parts[:24])


class Memory:
    def __init__(self, db_path, files_dir=None, max_gb=1000, log=print):
        self.files_dir, self.max_bytes, self.log = files_dir, int(max_gb * 1e9), log
        self.lock = threading.RLock()
        self.db_path = db_path
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self._init()

    def _init(self):
        with self.lock:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS facts(
              id INTEGER PRIMARY KEY, text TEXT NOT NULL, norm TEXT UNIQUE, category TEXT, source TEXT,
              source_type TEXT, source_date REAL, created REAL, updated REAL, expires REAL,
              status TEXT DEFAULT 'unverified', votes TEXT, verified_at REAL, refuted_at REAL,
              hits INTEGER DEFAULT 0, doc_id INTEGER);
            CREATE INDEX IF NOT EXISTS facts_status ON facts(status);
            CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
              text, content='facts', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
            CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
              INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text); END;
            CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
              INSERT INTO facts_fts(facts_fts, rowid, text) VALUES('delete', old.id, old.text); END;
            CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE OF text ON facts BEGIN
              INSERT INTO facts_fts(facts_fts, rowid, text) VALUES('delete', old.id, old.text);
              INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text); END;
            CREATE TABLE IF NOT EXISTS docs(
              id INTEGER PRIMARY KEY, name TEXT, path TEXT, sha TEXT UNIQUE, size INTEGER, added REAL, chunks INTEGER);
            """)
            self.db.commit()

    def add_fact(self, text, category="general", source="", source_type="web", source_date=None,
                 status="unverified", ttl_days="auto", doc_id=None):
        text = re.sub(r"\s+", " ", text or "").strip()
        n = norm_text(text)
        if len(n) < 3:
            return None, False
        now = time.time()
        with self.lock:
            row = self.db.execute("SELECT id, status FROM facts WHERE norm=?", (n,)).fetchone()
            if row:
                if row["status"] != "refuted":
                    self.db.execute("UPDATE facts SET updated=? WHERE id=?", (now, row["id"]))
                    self.db.commit()
                return row["id"], False
            ttl = TTL_DAYS.get(category, TTL_DAYS["general"]) if ttl_days == "auto" else ttl_days
            expires = ((source_date or now) + ttl * DAY) if ttl is not None else None
            if expires is not None and expires < now and status in ACTIVE:
                status = "stale"
            cur = self.db.execute(
                "INSERT INTO facts(text,norm,category,source,source_type,source_date,created,updated,expires,status,votes,doc_id)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (text, n, category, source, source_type, source_date, now, now, expires, status, "{}", doc_id))
            self.db.commit()
            return cur.lastrowid, True

    def set_verdict(self, fact_id, votes, ratio=0.75):
        status, counts = decide(votes, ratio)
        now = time.time()
        with self.lock:
            self.db.execute("UPDATE facts SET votes=?, status=?, verified_at=?, updated=?, refuted_at=? WHERE id=?",
                            (json.dumps(votes, ensure_ascii=False), status, now, now,
                             now if status == "refuted" else None, fact_id))
            self.db.commit()
        return status, counts

    def set_status(self, fact_id, status):
        now = time.time()
        with self.lock:
            self.db.execute("UPDATE facts SET status=?, updated=?, refuted_at=? WHERE id=?",
                            (status, now, now if status == "refuted" else None, fact_id))
            self.db.commit()

    def renew(self, fact_id, ttl_days="auto"):
        with self.lock:
            row = self.db.execute("SELECT category FROM facts WHERE id=?", (fact_id,)).fetchone()
            if not row:
                return
            ttl = TTL_DAYS.get(row["category"], TTL_DAYS["general"]) if ttl_days == "auto" else ttl_days
            now = time.time()
            self.db.execute("UPDATE facts SET status='unverified', votes='{}', verified_at=NULL, updated=?, expires=? WHERE id=?",
                            (now, now + ttl * DAY if ttl is not None else None, fact_id))
            self.db.commit()

    def delete_fact(self, fact_id):
        with self.lock:
            self.db.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            self.db.commit()

    def get(self, fact_id):
        with self.lock:
            return self.db.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()

    def search(self, query, limit=8, statuses=ACTIVE):
        q = fts_query(query)
        if not q:
            return []
        now = time.time()
        marks = ",".join("?" * len(statuses))
        with self.lock:
            rows = self.db.execute(
                f"SELECT f.*, bm25(facts_fts) AS rank FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
                f"WHERE facts_fts MATCH ? AND f.status IN ({marks}) AND (f.expires IS NULL OR f.expires > ?) "
                f"ORDER BY rank LIMIT ?", (q, *statuses, now, limit * 3)).fetchall()
            scored = sorted(rows, key=lambda r: r["rank"] * (1.4 if r["status"] == "verified" else 1.0))
            out = scored[:limit]
            if out:
                self.db.executemany("UPDATE facts SET hits=hits+1 WHERE id=?", [(r["id"],) for r in out])
                self.db.commit()
            return out

    def list_facts(self, status=None, query=None, limit=500):
        with self.lock:
            if query:
                q = fts_query(query)
                if not q:
                    return []
                sql = ("SELECT f.* FROM facts_fts JOIN facts f ON f.id=facts_fts.rowid WHERE facts_fts MATCH ?"
                       + (" AND f.status=?" if status else "") + " ORDER BY f.updated DESC LIMIT ?")
                args = (q, status, limit) if status else (q, limit)
            else:
                sql = "SELECT * FROM facts" + (" WHERE status=?" if status else "") + " ORDER BY updated DESC LIMIT ?"
                args = (status, limit) if status else (limit,)
            return self.db.execute(sql, args).fetchall()

    def unverified_facts(self, limit=8):
        with self.lock:
            return self.db.execute(
                "SELECT * FROM facts WHERE status='unverified' AND source_type NOT IN ('file','user') "
                "AND (expires IS NULL OR expires > ?) ORDER BY created LIMIT ?", (time.time(), limit)).fetchall()

    def stale_facts(self, limit=5):
        with self.lock:
            return self.db.execute("SELECT * FROM facts WHERE status='stale' AND source_type NOT IN ('file','user') "
                                   "ORDER BY hits DESC, updated DESC LIMIT ?", (limit,)).fetchall()

    def sweep_expired(self):
        now = time.time()
        with self.lock:
            cur = self.db.execute("UPDATE facts SET status='stale', updated=? WHERE expires IS NOT NULL AND expires < ? "
                                  "AND status IN ('verified','unverified','disputed')", (now, now))
            self.db.commit()
            return cur.rowcount

    def purge(self, quarantine_days=3, stale_days=30):
        now = time.time()
        with self.lock:
            a = self.db.execute("DELETE FROM facts WHERE status='refuted' AND refuted_at <= ?",
                                (now - quarantine_days * DAY,)).rowcount
            b = self.db.execute("DELETE FROM facts WHERE status='stale' AND source_type NOT IN ('file','user') "
                                "AND updated <= ?", (now - stale_days * DAY,)).rowcount
            self.db.commit()
            return {"refuted": a, "stale": b}

    def disk_usage(self):
        total = 0
        for suffix in ("", "-wal", "-shm"):
            p = self.db_path + suffix
            if os.path.exists(p):
                total += os.path.getsize(p)
        if self.files_dir and os.path.isdir(self.files_dir):
            for root, _, files in os.walk(self.files_dir):
                total += sum(os.path.getsize(os.path.join(root, f)) for f in files)
        return total

    def enforce_quota(self, max_bytes=None):
        limit = self.max_bytes if max_bytes is None else max_bytes
        removed = 0
        while self.disk_usage() > limit:
            with self.lock:
                ids = [r[0] for r in self.db.execute(
                    "SELECT id FROM facts WHERE source_type NOT IN ('user') AND status IN ('stale','unverified','disputed','refuted') "
                    "ORDER BY hits, updated LIMIT 500")]
                if not ids:
                    break
                self.db.executemany("DELETE FROM facts WHERE id=?", [(i,) for i in ids])
                self.db.commit()
                try:
                    self.db.execute("INSERT INTO facts_fts(facts_fts) VALUES('optimize')")
                    self.db.commit()
                except Exception:
                    pass
            removed += len(ids)
        return removed

    def stats(self):
        with self.lock:
            by = {r[0]: r[1] for r in self.db.execute("SELECT status, COUNT(*) FROM facts GROUP BY status")}
            docs = self.db.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        return {"by_status": by, "total": sum(by.values()), "docs": docs, "bytes": self.disk_usage()}

    def doc_by_sha(self, sha):
        with self.lock:
            return self.db.execute("SELECT * FROM docs WHERE sha=?", (sha,)).fetchone()

    def add_doc(self, name, path, sha, size):
        with self.lock:
            cur = self.db.execute("INSERT INTO docs(name,path,sha,size,added,chunks) VALUES(?,?,?,?,?,0)",
                                  (name, path, sha, size, time.time()))
            self.db.commit()
            return cur.lastrowid

    def set_doc_chunks(self, doc_id, n):
        with self.lock:
            self.db.execute("UPDATE docs SET chunks=? WHERE id=?", (n, doc_id))
            self.db.commit()

    def close(self):
        with self.lock:
            self.db.close()
