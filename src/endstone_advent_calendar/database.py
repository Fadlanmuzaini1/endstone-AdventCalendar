"""Lapisan SQLite.

Dua kelas:

  Database       Logika SQL sinkron. Satu instance = satu koneksi, dan HARUS
                 dipakai hanya dari satu thread (thread worker).
  AsyncDatabase  Satu thread worker + antrean. Plugin memanggil submit() dari
                 thread server (tidak pernah memblokir), lalu drain() dipanggil
                 periodik DI THREAD SERVER lewat scheduler Endstone sehingga
                 callback (yang menyentuh API Endstone) selalu berjalan di thread
                 server. Thread worker TIDAK PERNAH menyentuh API Endstone.

Jaminan anti klaim ganda berlapis:
  1. Semua operasi diserialkan oleh satu worker (FIFO).
  2. Setiap klaim dalam transaksi BEGIN IMMEDIATE.
  3. UNIQUE(uuid, year, month, day) di level database.

Klaim dua fase (alur dipakai di Tahap 7):
  begin_claim()  -> baris 'pending' (juga menahan jatah batas IP)
  [pemberian hadiah di thread server]
  commit_claim() -> 'claimed'            bila RewardResult.should_commit
  cancel_claim() -> baris dihapus        bila tidak
Baris 'pending' yang tersisa karena crash dipulihkan oleh recover_pending()
menjadi 'claimed' (fail-closed: lebih baik pemain minta admin reset daripada
hadiah ganda). Admin diberi tahu lewat log.

Privasi IP: IP mentah TIDAK disimpan. Yang disimpan HMAC-SHA256 ber-salt acak.
Ini pseudonimisasi, bukan anonimisasi penuh: ruang IPv4 kecil sehingga siapa
pun yang memegang database DAN salt bisa menebak balik. Cukup untuk mencegah
pembacaan sekilas, bukan untuk melawan penyerang yang punya akses file.
"""

from __future__ import annotations

import hashlib
import hmac
import queue
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator

SCHEMA_VERSION = 1


class DatabaseError(Exception):
    pass


class BeginStatus(Enum):
    OK = "ok"
    ALREADY_CLAIMED = "already-claimed"
    IN_PROGRESS = "in-progress"      # klaim yang sama sedang diproses
    IP_LIMIT = "ip-limit-reached"


@dataclass(frozen=True)
class BeginResult:
    status: BeginStatus
    claim_id: int | None = None


# PERHATIAN: jangan menaruh tanda titik-koma di komentar skema (dipecah per ";").
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS players (
    uuid      TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    last_seen INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_players_name ON players(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS claims (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    uuid        TEXT    NOT NULL,
    player_name TEXT    NOT NULL,
    year        INTEGER NOT NULL,
    month       INTEGER NOT NULL,
    day         INTEGER NOT NULL,
    status      TEXT    NOT NULL CHECK (status IN ('pending', 'claimed')),
    claim_date  TEXT    NOT NULL,   -- tanggal kalender (ISO, zona kalender) saat klaim
    claimed_at  INTEGER NOT NULL,   -- epoch UTC (detik)
    ip_hash     TEXT,               -- NULL bila IP tidak tersedia / diabaikan
    UNIQUE (uuid, year, month, day)
);
CREATE INDEX IF NOT EXISTS idx_claims_ip   ON claims(ip_hash, year, month, day) WHERE ip_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_claims_uuid ON claims(uuid, year, month);
"""


class Database:
    """Sinkron, thread-confined. Semua query diparameterisasi."""

    def __init__(self, path: Path | str, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        try:
            for pragma in ("journal_mode=WAL", "synchronous=FULL",
                           "foreign_keys=ON", "busy_timeout=5000"):
                self._conn.execute(f"PRAGMA {pragma}")
            self._init_schema()
            self._salt = bytes.fromhex(self._get_or_create_salt())
        except Exception:
            self._conn.close()
            raise

    # ----------------------------------------------------------- internals
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    def _init_schema(self) -> None:
        with self._tx() as c:
            # Catatan: executescript() melakukan COMMIT sendiri, jadi pernyataan dijalankan satu per satu.
            for statement in filter(None, (s.strip() for s in _SCHEMA.split(";"))):
                c.execute(statement)
            row = c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is None:
                c.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                          (str(SCHEMA_VERSION),))
            elif int(row["value"]) > SCHEMA_VERSION:
                raise DatabaseError(
                    f"Database dibuat oleh versi plugin yang lebih baru "
                    f"(schema {row['value']} > {SCHEMA_VERSION})."
                )
            # Titik migrasi masa depan: if versi < SCHEMA_VERSION: jalankan migrasi.

    def _get_or_create_salt(self) -> str:
        with self._tx() as c:
            row = c.execute("SELECT value FROM meta WHERE key='ip_salt'").fetchone()
            if row:
                return row["value"]
            salt = secrets.token_hex(16)
            c.execute("INSERT INTO meta(key, value) VALUES('ip_salt', ?)", (salt,))
            return salt

    def _hash_ip(self, ip: str) -> str:
        return hmac.new(self._salt, ip.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _ip_limit_reached(c: sqlite3.Connection, ip_hash: str, uuid: str, year: int,
                          month: int, day: int, limit: int, scope: str) -> bool:
        if scope == "day":
            n = c.execute(
                "SELECT COUNT(DISTINCT uuid) FROM claims "
                "WHERE ip_hash=? AND year=? AND month=? AND day=? AND uuid<>?",
                (ip_hash, year, month, day, uuid)).fetchone()[0]
        elif scope == "period":
            n = c.execute(
                "SELECT COUNT(DISTINCT uuid) FROM claims "
                "WHERE ip_hash=? AND year=? AND month=? AND uuid<>?",
                (ip_hash, year, month, uuid)).fetchone()[0]
        elif scope == "total":
            n = c.execute(
                "SELECT COUNT(*) FROM claims WHERE ip_hash=? AND year=? AND month=?",
                (ip_hash, year, month)).fetchone()[0]
        else:
            raise DatabaseError(f"ip scope tidak dikenal: {scope!r}")
        return n >= limit

    # -------------------------------------------------------------- claims
    def begin_claim(self, uuid: str, name: str, year: int, month: int, day: int,
                    claim_date: str, ip: str | None = None, ip_limit: int = -1,
                    ip_scope: str = "day") -> BeginResult:
        """Fase 1. `ip` harus sudah dinormalisasi (utils.normalize_ip) atau None."""
        now = int(self._clock())
        ip_hash = self._hash_ip(ip) if ip else None
        with self._tx() as c:
            row = c.execute(
                "SELECT status FROM claims WHERE uuid=? AND year=? AND month=? AND day=?",
                (uuid, year, month, day)).fetchone()
            if row is not None:
                return BeginResult(BeginStatus.ALREADY_CLAIMED if row["status"] == "claimed"
                                   else BeginStatus.IN_PROGRESS)
            if ip_hash and ip_limit != -1 and self._ip_limit_reached(
                    c, ip_hash, uuid, year, month, day, ip_limit, ip_scope):
                return BeginResult(BeginStatus.IP_LIMIT)
            cur = c.execute(
                "INSERT INTO claims(uuid, player_name, year, month, day, status, claim_date, "
                "claimed_at, ip_hash) VALUES(?,?,?,?,?, 'pending', ?,?,?)",
                (uuid, name, year, month, day, claim_date, now, ip_hash))
            return BeginResult(BeginStatus.OK, cur.lastrowid)

    def commit_claim(self, claim_id: int) -> bool:
        with self._tx() as c:
            cur = c.execute(
                "UPDATE claims SET status='claimed', claimed_at=? WHERE id=? AND status='pending'",
                (int(self._clock()), claim_id))
            return cur.rowcount == 1

    def cancel_claim(self, claim_id: int) -> bool:
        with self._tx() as c:
            cur = c.execute("DELETE FROM claims WHERE id=? AND status='pending'", (claim_id,))
            return cur.rowcount == 1

    def get_claimed_days(self, uuid: str, year: int, month: int) -> frozenset[int]:
        """Hari yang diklaim atau sedang diklaim (pending dianggap terpakai)."""
        rows = self._conn.execute(
            "SELECT day FROM claims WHERE uuid=? AND year=? AND month=?",
            (uuid, year, month)).fetchall()
        return frozenset(r["day"] for r in rows)

    def recover_pending(self) -> list[dict[str, Any]]:
        """Dipanggil saat startup: ubah sisa 'pending' menjadi 'claimed'."""
        with self._tx() as c:
            rows = c.execute(
                "SELECT id, uuid, player_name, year, month, day FROM claims WHERE status='pending'"
            ).fetchall()
            if rows:
                c.execute("UPDATE claims SET status='claimed' WHERE status='pending'")
            return [dict(r) for r in rows]

    # --------------------------------------------------------------- admin
    def reset_day(self, uuid: str, year: int, month: int, day: int) -> int:
        with self._tx() as c:
            return c.execute("DELETE FROM claims WHERE uuid=? AND year=? AND month=? AND day=?",
                             (uuid, year, month, day)).rowcount

    def reset_all(self, uuid: str, year: int, month: int) -> int:
        with self._tx() as c:
            return c.execute("DELETE FROM claims WHERE uuid=? AND year=? AND month=?",
                             (uuid, year, month)).rowcount

    # ------------------------------------------------------------- players
    def upsert_player(self, uuid: str, name: str) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO players(uuid, name, last_seen) VALUES(?,?,?) "
                "ON CONFLICT(uuid) DO UPDATE SET name=excluded.name, last_seen=excluded.last_seen",
                (uuid, name, int(self._clock())))

    def lookup_player(self, name: str) -> tuple[str, str] | None:
        """(uuid, nama) pemain terbaru dengan nama itu (tak peka huruf besar/kecil)."""
        row = self._conn.execute(
            "SELECT uuid, name FROM players WHERE name = ? COLLATE NOCASE "
            "ORDER BY last_seen DESC LIMIT 1", (name,)).fetchone()
        return (row["uuid"], row["name"]) if row else None

    def close(self) -> None:
        self._conn.close()


# =============================================================== async layer
Callback = Callable[[Any, "Exception | None"], None]


class AsyncDatabase:
    """Worker thread tunggal + antrean hasil yang dikuras di thread server."""

    def __init__(self, path: Path | str, logger: Any,
                 clock: Callable[[], float] = time.time) -> None:
        self._path, self._log, self._clock = path, logger, clock
        self._jobs: queue.Queue[tuple[Callable[[Database], Any], Callback | None] | None] = queue.Queue()
        self._done: queue.Queue[tuple[Callback | None, Any, Exception | None]] = queue.Queue()
        self._lock = threading.Lock()
        self._outstanding = 0
        self._accepting = False
        self._ready = threading.Event()
        self._open_error: Exception | None = None
        self._thread: threading.Thread | None = None

    # ----------------------------------------------------------- lifecycle
    def start(self, timeout: float = 15.0) -> None:
        if self._thread is not None:
            raise DatabaseError("AsyncDatabase sudah berjalan.")
        self._thread = threading.Thread(target=self._run, name="AdventCalendar-DB", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise DatabaseError("Timeout saat membuka database.")
        if self._open_error is not None:
            raise DatabaseError(f"Gagal membuka database: {self._open_error}") from self._open_error
        self._accepting = True

    def flush(self, timeout: float = 10.0) -> bool:
        """Tunggu semua job + callback (termasuk job lanjutan dari callback) selesai.
        Panggil dari thread server. Mengembalikan False bila timeout."""
        deadline = time.monotonic() + timeout
        while True:
            self.drain()
            with self._lock:
                if self._outstanding == 0:
                    return True
            if time.monotonic() >= deadline:
                self._log.warning("AdventCalendar: flush database timeout; beberapa operasi belum selesai.")
                return False
            time.sleep(0.005)

    def stop(self, timeout: float = 10.0) -> None:
        if self._thread is None:
            return
        self.flush(timeout)
        with self._lock:
            self._accepting = False
        self._jobs.put(None)
        self._thread.join(timeout)
        if self._thread.is_alive():
            self._log.warning("AdventCalendar: thread database belum berhenti tepat waktu.")
        self._thread = None

    # ---------------------------------------------------------------- API
    def submit(self, fn: Callable[[Database], Any], callback: Callback | None = None) -> None:
        """Jadwalkan `fn(db)` di worker. `callback(result, error)` dipanggil di
        thread server saat drain(). Tidak pernah memblokir."""
        with self._lock:
            if not self._accepting:
                raise DatabaseError("Database tidak aktif.")
            self._outstanding += 1
        self._jobs.put((fn, callback))

    def drain(self, limit: int = 256) -> int:
        """Jalankan callback hasil. WAJIB dipanggil dari thread server (scheduler)."""
        handled = 0
        while handled < limit:
            try:
                callback, result, error = self._done.get_nowait()
            except queue.Empty:
                break
            try:
                if callback is not None:
                    callback(result, error)
                elif error is not None:
                    self._log.error(f"AdventCalendar: operasi database gagal: {error!r}")
            except Exception as exc:  # noqa: BLE001 - jangan biarkan satu callback menjatuhkan scheduler
                self._log.error(f"AdventCalendar: callback database melempar error: {exc!r}")
            finally:
                with self._lock:
                    self._outstanding -= 1
            handled += 1
        return handled

    # -------------------------------------------------------------- worker
    def _run(self) -> None:
        try:
            db = Database(self._path, clock=self._clock)
        except Exception as exc:  # noqa: BLE001
            self._open_error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            while True:
                job = self._jobs.get()
                if job is None:
                    break
                fn, callback = job
                try:
                    result, error = fn(db), None
                except Exception as exc:  # noqa: BLE001
                    result, error = None, exc
                self._done.put((callback, result, error))
        finally:
            db.close()
