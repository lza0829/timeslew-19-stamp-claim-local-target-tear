from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    """普通事务：只读或单连接内的短事务，失败回滚。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def write_tx():
    """

    写侧串行事务：进入即拿写锁（BEGIN IMMEDIATE），
    把「判定跟随口径 → 读设备 local / 在途单 target → 落戳」收成一个不可分割的临界区。
    判定或落库任一步抛错，整笔回滚，库里不留半截戳。

    固定加锁顺序（所有写事务一致，避免交错死锁）：
      clock_rules(1) → devices(按 id) → sync_tickets(按 id) → write_stamps
    """
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          local_ms INTEGER NOT NULL,
          drift_ppm INTEGER NOT NULL DEFAULT 0,
          sync_state TEXT NOT NULL DEFAULT '空闲',
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS sources (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          reachable INTEGER NOT NULL DEFAULT 1,
          offset_ms INTEGER NOT NULL DEFAULT 0,
          weight INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sync_tickets (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          source_id INTEGER NOT NULL,
          mode TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT '在途',
          target_ms INTEGER NOT NULL,
          locked_offset_ms INTEGER,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(source_id) REFERENCES sources(id)
        );
        CREATE TABLE IF NOT EXISTS step_runs (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          before_ms INTEGER NOT NULL,
          after_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          result TEXT NOT NULL,
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS slew_runs (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          rate_ppm INTEGER NOT NULL,
          remain_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          result TEXT NOT NULL,
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS write_stamps (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          stamp_ms INTEGER NOT NULL,
          follow TEXT NOT NULL,
          basis TEXT NOT NULL DEFAULT '',
          local_snapshot_ms INTEGER,
          target_snapshot_ms INTEGER,
          at TEXT NOT NULL,
          payload TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS drift_rows (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          status TEXT NOT NULL DEFAULT '待核',
          gap_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS align_bucket (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS clock_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          default_mode TEXT NOT NULL DEFAULT '缓变',
          step_threshold_ms INTEGER NOT NULL DEFAULT 5000,
          slew_rate_ppm INTEGER NOT NULL DEFAULT 200,
          stamp_follow TEXT NOT NULL DEFAULT '跟新钟'
        );
        """
    )
    _migrate_columns(conn)


def _migrate_columns(conn: sqlite3.Connection) -> None:
    """给已存在的旧库补齐写戳快照列（幂等），并尽量回填遗留行。"""
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(write_stamps)").fetchall()}
    additions = {
        "basis": "TEXT NOT NULL DEFAULT ''",
        "local_snapshot_ms": "INTEGER",
        "target_snapshot_ms": "INTEGER",
    }
    for col, decl in additions.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE write_stamps ADD COLUMN {col} {decl}")
    # 迁移前的老戳没有口径/快照：标 legacy，能从校时单捞回 target 的尽量捞回。
    conn.execute("UPDATE write_stamps SET basis='legacy' WHERE basis=''")
    conn.execute(
        """
        UPDATE write_stamps
           SET target_snapshot_ms = (
                 SELECT target_ms FROM sync_tickets
                 WHERE sync_tickets.id = write_stamps.ticket_id
               )
         WHERE target_snapshot_ms IS NULL AND ticket_id IS NOT NULL
        """
    )
