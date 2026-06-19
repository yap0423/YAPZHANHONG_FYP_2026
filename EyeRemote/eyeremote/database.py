"""
SQLite database layer for EyeRemote.

Schema adjustment from the original design doc:
- CALIBRATION stores model_path (path to .pkl) instead of polynomial
  coefficients, because EyeTrax persists the full sklearn Ridge model
  as a pickle file via GazeEstimator.save_model().
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from eyeremote.config import DB_PATH


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                name         TEXT    NOT NULL UNIQUE,
                face_embedding BLOB  NOT NULL,
                created_date DATETIME DEFAULT CURRENT_TIMESTAMP,
                last_used    DATETIME
            );

            CREATE TABLE IF NOT EXISTS calibration (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id        INTEGER NOT NULL UNIQUE,
                model_path     TEXT    NOT NULL,
                screen_width   INTEGER NOT NULL,
                screen_height  INTEGER NOT NULL,
                points_used    INTEGER DEFAULT 9,
                calibrated_date DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id          INTEGER NOT NULL UNIQUE,
                filter_type      TEXT    DEFAULT 'none',
                model_type       TEXT    DEFAULT 'ridge',
                audio_feedback   INTEGER DEFAULT 1,
                camera_index     INTEGER DEFAULT 0,
                face_timeout     INTEGER DEFAULT 60,
                ui_hover_ms      INTEGER DEFAULT 1200,
                updated_date     DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS toolbox (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id            INTEGER NOT NULL UNIQUE,
                dwell_threshold    REAL    DEFAULT 0.8,
                blink_pattern      TEXT    DEFAULT 'double',
                blink_timeout      REAL    DEFAULT 0.5,
                toolbar_order      TEXT    DEFAULT NULL,
                tool_right_click   TEXT    DEFAULT 'dwell',
                tool_left_click    TEXT    DEFAULT 'blink',
                tool_scroll        TEXT    DEFAULT 'edge',
                tool_scroll_zone   INTEGER DEFAULT 10,
                tool_scroll_speed  INTEGER DEFAULT 200,
                tool_drag_drop     TEXT    DEFAULT 'dwell',
                tool_keyboard      TEXT    DEFAULT 'dwell',
                updated_date       DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
        """)
        # Migrations for calibration table
        try:
            conn.execute("ALTER TABLE calibration ADD COLUMN accuracy_px REAL DEFAULT NULL")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE calibration ADD COLUMN accuracy_date DATETIME DEFAULT NULL")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE toolbox ADD COLUMN left_blink_hold REAL DEFAULT 2.0")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE toolbox ADD COLUMN right_blink_hold REAL DEFAULT 2.0")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE toolbox ADD COLUMN tool_scroll_zone INTEGER DEFAULT 30")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE toolbox ADD COLUMN tool_scroll_speed INTEGER DEFAULT 200")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE toolbox ADD COLUMN corner_hide_hold REAL DEFAULT 1.0")
        except Exception:
            pass


# ── Users ──────────────────────────────────────────────────────────────────

def add_user(name: str, face_embedding: bytes) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO users (name, face_embedding) VALUES (?, ?)",
            (name, face_embedding),
        )
        user_id = cur.lastrowid
        conn.execute("INSERT INTO settings (user_id) VALUES (?)", (user_id,))
        conn.execute("INSERT INTO toolbox (user_id) VALUES (?)", (user_id,))
    return user_id


def get_all_users() -> list:
    with _connect() as conn:
        return conn.execute("SELECT * FROM users ORDER BY name").fetchall()


def get_user(user_id: int) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def delete_user(user_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))


def update_last_used(user_id: int) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE users SET last_used=? WHERE id=?",
            (datetime.now().isoformat(), user_id),
        )


# ── Calibration ────────────────────────────────────────────────────────────

def save_calibration(
    user_id: int,
    model_path: str,
    screen_width: int,
    screen_height: int,
    points_used: int = 9,
    accuracy_px: Optional[float] = None,
) -> None:
    now = datetime.now().isoformat()
    acc_date = now if accuracy_px is not None else None
    with _connect() as conn:
        conn.execute("""
            INSERT INTO calibration
                (user_id, model_path, screen_width, screen_height, points_used,
                 accuracy_px, accuracy_date, calibrated_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                model_path=excluded.model_path,
                screen_width=excluded.screen_width,
                screen_height=excluded.screen_height,
                points_used=calibration.points_used + excluded.points_used,
                accuracy_px=excluded.accuracy_px,
                accuracy_date=excluded.accuracy_date,
                calibrated_date=excluded.calibrated_date
        """, (user_id, model_path, screen_width, screen_height, points_used,
              accuracy_px, acc_date, now))


def save_accuracy(user_id: int, accuracy_px: float) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE calibration SET accuracy_px=?, accuracy_date=? WHERE user_id=?",
            (round(accuracy_px, 1), datetime.now().isoformat(), user_id),
        )


def get_calibration(user_id: int) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM calibration WHERE user_id=?", (user_id,)
        ).fetchone()


def has_calibration(user_id: int) -> bool:
    row = get_calibration(user_id)
    return row is not None and Path(row["model_path"]).exists()


# ── Settings ───────────────────────────────────────────────────────────────

def get_settings(user_id: int) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM settings WHERE user_id=?", (user_id,)
        ).fetchone()


def update_settings(user_id: int, **kwargs) -> None:
    if not kwargs:
        return
    cols = ", ".join(f"{k}=?" for k in kwargs)
    vals = list(kwargs.values()) + [datetime.now().isoformat(), user_id]
    with _connect() as conn:
        conn.execute(
            f"UPDATE settings SET {cols}, updated_date=? WHERE user_id=?", vals
        )


# ── Toolbox ────────────────────────────────────────────────────────────────

def get_toolbox(user_id: int) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM toolbox WHERE user_id=?", (user_id,)
        ).fetchone()
        if row is None:
            # Auto-create row if missing (existing users before migration)
            conn.execute("INSERT OR IGNORE INTO toolbox (user_id) VALUES (?)", (user_id,))
            row = conn.execute(
                "SELECT * FROM toolbox WHERE user_id=?", (user_id,)
            ).fetchone()
        return row


def update_toolbox(user_id: int, **kwargs) -> None:
    if not kwargs:
        return
    cols = ", ".join(f"{k}=?" for k in kwargs)
    vals = list(kwargs.values()) + [datetime.now().isoformat(), user_id]
    with _connect() as conn:
        conn.execute(
            f"UPDATE toolbox SET {cols}, updated_date=? WHERE user_id=?", vals
        )
