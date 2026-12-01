"""遗留库迁移：旧结构 write_stamps 没有 basis/快照列，启动迁移后不崩、可重放。"""


def test_migration_from_legacy_schema(tmp_path, monkeypatch):
    import app.db as dbmod

    db_path = str(tmp_path / "legacy.db")
    monkeypatch.setattr(dbmod, "DB_PATH", db_path)

    # 手工建一个「旧版」库：write_stamps 只有老列
    conn = dbmod.connect()
    conn.executescript(
        """
        CREATE TABLE devices (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, local_ms INTEGER NOT NULL,
          drift_ppm INTEGER NOT NULL DEFAULT 0, sync_state TEXT NOT NULL DEFAULT '空闲', note TEXT
        );
        CREATE TABLE sources (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, reachable INTEGER NOT NULL DEFAULT 1,
          offset_ms INTEGER NOT NULL DEFAULT 0, weight INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE sync_tickets (
          id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL, source_id INTEGER NOT NULL,
          mode TEXT NOT NULL, status TEXT NOT NULL DEFAULT '在途', target_ms INTEGER NOT NULL,
          locked_offset_ms INTEGER, opened_at TEXT NOT NULL, closed_at TEXT, detail TEXT
        );
        CREATE TABLE write_stamps (
          id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL, ticket_id INTEGER,
          stamp_ms INTEGER NOT NULL, follow TEXT NOT NULL, at TEXT NOT NULL, payload TEXT
        );
        CREATE TABLE clock_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1), default_mode TEXT NOT NULL DEFAULT '缓变',
          step_threshold_ms INTEGER NOT NULL DEFAULT 5000, slew_rate_ppm INTEGER NOT NULL DEFAULT 200,
          stamp_follow TEXT NOT NULL DEFAULT '跟新钟'
        );
        """
    )
    conn.execute("INSERT INTO devices(name, local_ms) VALUES ('旧设备', 1000)")
    conn.execute("INSERT INTO sources(name) VALUES ('旧源')")
    conn.execute(
        "INSERT INTO sync_tickets(device_id, source_id, mode, status, target_ms, opened_at) "
        "VALUES (1,1,'缓变','在途',1320,'2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO clock_rules(id, default_mode, step_threshold_ms, slew_rate_ppm, stamp_follow) "
        "VALUES (1,'缓变',5000,200,'跟新钟')"
    )
    # 旧戳：跟新钟、stamp 等于当时 target；和一条无单旧戳
    conn.execute(
        "INSERT INTO write_stamps(device_id, ticket_id, stamp_ms, follow, at) VALUES (1,1,1320,'跟新钟','2026-01-01T00:01:00Z')"
    )
    conn.execute(
        "INSERT INTO write_stamps(device_id, ticket_id, stamp_ms, follow, at) VALUES (1,NULL,1000,'跟旧钟','2026-01-01T00:02:00Z')"
    )
    conn.commit()
    conn.close()

    # 触发迁移（init_schema 在 seed 内调用）
    from app.seed import seed_if_empty
    seed_if_empty()  # 设备已存在，不会重复 seed

    from app.services.stamp_service import replay_expected

    conn = dbmod.connect()
    rows = [dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id").fetchall()]
    conn.close()

    assert all("basis" in r and "local_snapshot_ms" in r for r in rows)
    legacy_target, legacy_idle = rows[0], rows[1]
    assert legacy_target["basis"] == "legacy"
    # target 快照能从校时单捞回，重放相符
    rt = replay_expected(legacy_target)
    assert rt["expected_ms"] == 1320 and rt["ok"] is True
    # 无单旧戳缺 local 快照：不强行判 true，ok=None 如实标注无法核对
    rl = replay_expected(legacy_idle)
    assert rl["ok"] is None and rl["expected_ms"] is None

    # 迁移后新写戳走完整快照口径，不再是 legacy
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, base_url="http://test/api")
    new = c.post("/写戳", json={"device_id": 1}).json()
    assert new["basis"] == "target_ms" and new["stamp_ms"] == 1320
