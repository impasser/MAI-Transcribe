"""SQLite database layer with atomic quota control and 3-month log retention."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from app.auth import hash_password


TOTAL_QUOTA_PERIOD = "TOTAL"


def _normalize_quota_type(quota_type: Optional[str]) -> str:
    if quota_type in ("monthly", "total"):
        return quota_type
    return "monthly"


def _quota_period_key(quota_type: str, year_month: Optional[str] = None) -> str:
    if quota_type == "total":
        return TOTAL_QUOTA_PERIOD
    return year_month or current_year_month()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def current_year_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


class Database:
    """Thread-safe SQLite wrapper for users, quotas, usage logs, and login logs."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    monthly_quota_seconds INTEGER NOT NULL DEFAULT 3600,
                    quota_type TEXT NOT NULL DEFAULT 'monthly',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monthly_quotas (
                    user_id INTEGER NOT NULL,
                    year_month TEXT NOT NULL,
                    used_seconds REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, year_month),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    username TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    audio_duration_seconds REAL NOT NULL DEFAULT 0,
                    processing_ms INTEGER NOT NULL DEFAULT 0,
                    model TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL DEFAULT '',
                    user_hidden INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE INDEX IF NOT EXISTS idx_usage_logs_created_at ON usage_logs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_usage_logs_user_id ON usage_logs(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS login_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    username TEXT NOT NULL,
                    ip_address TEXT NOT NULL,
                    user_agent TEXT NOT NULL DEFAULT '',
                    success INTEGER NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE INDEX IF NOT EXISTS idx_login_logs_created_at ON login_logs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_login_logs_user_id ON login_logs(user_id, created_at DESC);
                """
            )
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(usage_logs)").fetchall()}
            if "user_hidden" not in cols:
                conn.execute("ALTER TABLE usage_logs ADD COLUMN user_hidden INTEGER NOT NULL DEFAULT 0;")
            user_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "quota_type" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN quota_type TEXT NOT NULL DEFAULT 'monthly';")

    def create_user(
        self,
        username: str,
        password: str,
        display_name: str = "",
        monthly_quota_seconds: int = 3600,
        quota_type: str = "monthly",
        is_active: bool = True,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        pw_hash = hash_password(password)
        q_type = _normalize_quota_type(quota_type)
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (username, display_name, password_hash, monthly_quota_seconds, quota_type, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (username.strip(), display_name.strip() or username.strip(), pw_hash, int(monthly_quota_seconds), q_type, 1 if is_active else 0, now, now),
            )
            user_id = cur.lastrowid
        return self.get_user_by_id(user_id)  # type: ignore[return-value]

    def get_user_by_id(self, user_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_username(self, username: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
            return dict(row) if row else None

    def update_user(
        self,
        user_id: int,
        display_name: Optional[str] = None,
        password: Optional[str] = None,
        monthly_quota_seconds: Optional[int] = None,
        quota_type: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        user = self.get_user_by_id(user_id)
        if not user:
            return None
        new_display = display_name.strip() if display_name is not None else user["display_name"]
        new_hash = hash_password(password) if password else user["password_hash"]
        new_quota = int(monthly_quota_seconds) if monthly_quota_seconds is not None else user["monthly_quota_seconds"]
        new_quota_type = _normalize_quota_type(quota_type) if quota_type is not None else _normalize_quota_type(user.get("quota_type"))
        new_active = (1 if is_active else 0) if is_active is not None else user["is_active"]
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE users
                SET display_name = ?, password_hash = ?, monthly_quota_seconds = ?, quota_type = ?, is_active = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_display, new_hash, new_quota, new_quota_type, new_active, utc_now_iso(), user_id),
            )
        return self.get_user_by_id(user_id)

    def delete_user(self, user_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return cur.rowcount > 0

    def list_users_with_usage(self, year_month: Optional[str] = None) -> list[dict[str, Any]]:
        ym = year_month or current_year_month()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT u.id, u.username, u.display_name, u.monthly_quota_seconds, u.quota_type, u.is_active,
                       u.created_at, u.updated_at,
                       COALESCE(q.used_seconds, 0) AS used_seconds
                FROM users u
                LEFT JOIN monthly_quotas q
                  ON q.user_id = u.id
                 AND q.year_month = CASE WHEN u.quota_type = 'total' THEN ? ELSE ? END
                ORDER BY u.id DESC
                """,
                (TOTAL_QUOTA_PERIOD, ym),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_user_quota_status(self, user_id: int, year_month: Optional[str] = None) -> dict[str, Any]:
        ym = year_month or current_year_month()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT u.monthly_quota_seconds, u.quota_type, COALESCE(q.used_seconds, 0) AS used_seconds
                FROM users u
                LEFT JOIN monthly_quotas q
                  ON q.user_id = u.id
                 AND q.year_month = CASE WHEN u.quota_type = 'total' THEN ? ELSE ? END
                WHERE u.id = ?
                """,
                (TOTAL_QUOTA_PERIOD, ym, user_id),
            ).fetchone()
            if not row:
                return {"quota_type": "monthly", "year_month": ym, "quota_seconds": 0, "used_seconds": 0.0, "remaining_seconds": 0.0}
            quota_type = _normalize_quota_type(row["quota_type"])
            quota = float(row["monthly_quota_seconds"])
            used = float(row["used_seconds"])
            return {
                "quota_type": quota_type,
                "year_month": ym if quota_type == "monthly" else None,
                "quota_seconds": quota,
                "used_seconds": round(used, 2),
                "remaining_seconds": round(max(0.0, quota - used), 2),
            }

    def reserve_quota(self, user_id: int, seconds: float, year_month: Optional[str] = None) -> tuple[bool, dict[str, Any]]:
        """Atomically check and reserve monthly or total quota seconds."""
        ym = year_month or current_year_month()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    """
                    SELECT u.monthly_quota_seconds, u.quota_type, u.is_active, COALESCE(q.used_seconds, 0) AS used_seconds
                    FROM users u
                    LEFT JOIN monthly_quotas q
                      ON q.user_id = u.id
                     AND q.year_month = CASE WHEN u.quota_type = 'total' THEN ? ELSE ? END
                    WHERE u.id = ?
                    """,
                    (TOTAL_QUOTA_PERIOD, ym, user_id),
                ).fetchone()
                if not row or not row["is_active"]:
                    conn.execute("ROLLBACK;")
                    return False, {"quota_type": "monthly", "year_month": ym, "quota_seconds": 0, "used_seconds": 0, "remaining_seconds": 0}

                quota_type = _normalize_quota_type(row["quota_type"])
                period_key = _quota_period_key(quota_type, ym)
                quota = float(row["monthly_quota_seconds"])
                used = float(row["used_seconds"])
                if used + seconds > quota:
                    conn.execute("ROLLBACK;")
                    return False, {
                        "quota_type": quota_type,
                        "year_month": ym if quota_type == "monthly" else None,
                        "quota_seconds": quota,
                        "used_seconds": round(used, 2),
                        "remaining_seconds": round(max(0.0, quota - used), 2),
                    }

                conn.execute(
                    """
                    INSERT INTO monthly_quotas (user_id, year_month, used_seconds)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id, year_month) DO UPDATE SET used_seconds = used_seconds + excluded.used_seconds
                    """,
                    (user_id, period_key, seconds),
                )
                conn.execute("COMMIT;")
                new_used = used + seconds
                return True, {
                    "quota_type": quota_type,
                    "year_month": ym if quota_type == "monthly" else None,
                    "quota_seconds": quota,
                    "used_seconds": round(new_used, 2),
                    "remaining_seconds": round(max(0.0, quota - new_used), 2),
                }
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def refund_quota(self, user_id: int, seconds: float, year_month: Optional[str] = None) -> None:
        ym = year_month or current_year_month()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute("SELECT quota_type FROM users WHERE id = ?", (user_id,)).fetchone()
                quota_type = _normalize_quota_type(row["quota_type"]) if row else "monthly"
                period_key = _quota_period_key(quota_type, ym)
                conn.execute(
                    """
                    UPDATE monthly_quotas
                    SET used_seconds = MAX(0, used_seconds - ?)
                    WHERE user_id = ? AND year_month = ?
                    """,
                    (seconds, user_id, period_key),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def log_login(
        self,
        username: str,
        ip_address: str,
        user_agent: str,
        success: bool,
        user_id: Optional[int] = None,
        reason: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO login_logs (user_id, username, ip_address, user_agent, success, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, username, ip_address, user_agent[:500], 1 if success else 0, reason, utc_now_iso()),
            )

    def log_usage(
        self,
        user_id: Optional[int],
        username: str,
        filename: str,
        file_type: str,
        audio_duration_seconds: float,
        processing_ms: int,
        model: str,
        status: str,
        error_message: str = "",
        result_json: str = "",
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO usage_logs (
                    user_id, username, filename, file_type, audio_duration_seconds,
                    processing_ms, model, status, error_message, result_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    username,
                    filename,
                    file_type,
                    round(audio_duration_seconds, 2),
                    int(processing_ms),
                    model,
                    status,
                    error_message[:1000],
                    result_json,
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def get_usage_logs(
        self,
        user_id: Optional[int] = None,
        username: Optional[str] = None,
        limit: int = 100,
        include_result: bool = False,
        include_hidden: bool = True,
    ) -> list[dict[str, Any]]:
        cols = (
            "id, user_id, username, filename, file_type, audio_duration_seconds, "
            "processing_ms, model, status, error_message, created_at, "
            "CASE WHEN result_json LIKE '%\"speaker\":%' THEN 1 ELSE 0 END AS has_speaker"
        )
        if include_result:
            cols += ", result_json"
        query = f"SELECT {cols} FROM usage_logs WHERE 1=1"
        params: list[Any] = []
        if user_id is not None:
            query += " AND user_id = ?"
            params.append(user_id)
        if not include_hidden:
            query += " AND user_hidden = 0"
        if username:
            query += " AND username LIKE ?"
            params.append(f"%{username.strip()}%")
        query += " ORDER BY id DESC LIMIT ?"
        params.append(min(max(limit, 1), 1000))
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def clear_user_history(self, user_id: int) -> int:
        """Hide usage logs from user view and clear stored transcript payloads while keeping admin audit logs."""
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE usage_logs
                SET user_hidden = 1, result_json = ''
                WHERE user_id = ? AND user_hidden = 0
                """,
                (user_id,),
            )
            return cur.rowcount

    def get_usage_log_by_id(self, log_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM usage_logs WHERE id = ?", (log_id,)).fetchone()
            return dict(row) if row else None

    def get_login_logs(self, username: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        query = "SELECT id, user_id, username, ip_address, user_agent, success, reason, created_at FROM login_logs WHERE 1=1"
        params: list[Any] = []
        if username:
            query += " AND username LIKE ?"
            params.append(f"%{username.strip()}%")
        query += " ORDER BY id DESC LIMIT ?"
        params.append(min(max(limit, 1), 1000))
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def purge_old_logs(self, retention_days: int = 90) -> dict[str, int]:
        """Delete usage_logs and login_logs older than retention_days (default 90 = 3 months)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                u_cur = conn.execute("DELETE FROM usage_logs WHERE created_at < ?", (cutoff,))
                l_cur = conn.execute("DELETE FROM login_logs WHERE created_at < ?", (cutoff,))
                conn.execute("COMMIT;")
                return {
                    "usage_deleted": u_cur.rowcount,
                    "login_deleted": l_cur.rowcount,
                    "cutoff": cutoff,
                }
            except Exception:
                conn.execute("ROLLBACK;")
                raise
