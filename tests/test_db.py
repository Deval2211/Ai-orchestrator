from __future__ import annotations

from pathlib import Path

from ai_orchestrator.db import MIGRATIONS_DIR, Database


def _latest_version() -> int:
    versions = []
    for path in MIGRATIONS_DIR.glob("*.sql"):
        try:
            versions.append(int(path.stem.split("_", 1)[0]))
        except ValueError:
            continue
    return max(versions, default=0)


def test_initialize_creates_schema_and_wal(tmp_path: Path) -> None:
    db = Database(tmp_path / "orchestrator.db")
    db.initialize()
    assert db.schema_version() == _latest_version()
    with db.reader() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert mode.lower() == "wal"
    assert {"resources", "provider_instances", "plans", "executions", "events", "receipts"} <= tables


def test_initialize_is_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path / "orchestrator.db")
    db.initialize()
    db.initialize()
    assert db.schema_version() == _latest_version()
