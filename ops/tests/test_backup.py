"""Backups: SQLite always; PostgreSQL too when TEST_PG is set (as for the PMS and ledger tests)."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "ops"), str(ROOT / "pms")]

import backup                                     # noqa: E402


def make_pms_db(url):
    from app.db import make_engine
    from app.models import Role
    from app.seed import create_user, seed
    from sqlalchemy.orm import sessionmaker
    eng = make_engine(url)
    with sessionmaker(eng)() as db:
        seed(db)
        create_user(db, "admin", "admin-password", Role.ADMIN, "Admin")
    eng.dispose()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in ("PMS_DATABASE_URL", "LEDGER_DATABASE_URL", "ZC_DB_PATH", "RM_DB_PATH", "BACKUP_OFFSITE_DIR", "PG_BIN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("BACKUP_OFFSITE_DIR", str(tmp_path / "offsite"))
    return tmp_path


def test_sqlite_backup_offsite_copy_and_restore_test(env, monkeypatch):
    url = f"sqlite:///{env / 'pms.db'}"
    make_pms_db(url)
    monkeypatch.setenv("PMS_DATABASE_URL", url)
    assert backup.main(["--env", str(env / "none")]) == 0
    files = list((env / "backups").glob("pms-*.sqlite.gz"))
    assert len(files) == 1 and (env / "offsite" / files[0].name).is_file()
    assert "sha256" in (env / "backups" / "manifest.jsonl").read_text()
    assert backup.main(["--test", "--env", str(env / "none")]) == 0
    assert "OK restore test pms" in (env / "backups" / "backup.log").read_text()


def test_restore_test_fails_on_an_empty_database(env, monkeypatch):
    import sqlite3
    sqlite3.connect(env / "empty.db").close()
    monkeypatch.setenv("PMS_DATABASE_URL", f"sqlite:///{env / 'empty.db'}")
    assert backup.main(["--env", str(env / "none")]) == 0
    assert backup.main(["--test", "--env", str(env / "none")]) == 1
    assert "tables missing or empty" in (env / "backups" / "backup.log").read_text()


def test_missing_database_is_reported_not_crashed(env, monkeypatch):
    monkeypatch.setenv("PMS_DATABASE_URL", f"sqlite:///{env / 'gone.db'}")
    assert backup.main(["--env", str(env / "none")]) == 1


def test_old_backups_are_pruned(env, monkeypatch):
    folder = env / "backups"
    folder.mkdir()
    (folder / "pms-20200101-010101.dump").write_text("old")
    (folder / "pms-29990101-010101.dump").write_text("future")
    monkeypatch.setenv("BACKUP_KEEP_DAYS", "30")
    backup.prune(folder)
    assert sorted(p.name for p in folder.glob("*.dump")) == ["pms-29990101-010101.dump"]


@pytest.mark.skipif(not os.getenv("TEST_PG"), reason="needs TEST_PG")
def test_postgres_backup_and_restore_test(env, monkeypatch):
    sys.path.insert(0, str(ROOT / "pms"))
    from tests.dburl import fresh_url
    url = fresh_url(env, "bk")
    make_pms_db(url)
    monkeypatch.setenv("PMS_DATABASE_URL", url)
    assert backup.main(["--env", str(env / "none")]) == 0
    assert list((env / "backups").glob("pms-*.dump"))
    assert backup.main(["--test", "--env", str(env / "none")]) == 0


def test_wifi_and_room_files_backed_up_once_they_exist(env, monkeypatch):
    import sqlite3
    url = f"sqlite:///{env / 'pms.db'}"
    make_pms_db(url)
    monkeypatch.setenv("PMS_DATABASE_URL", url)
    monkeypatch.setenv("ZC_DB_PATH", str(env / "zc.db"))          # Wi-Fi never switched on: no file yet
    monkeypatch.setenv("RM_DB_PATH", str(env / "rm.db"))
    with sqlite3.connect(env / "rm.db") as c:
        c.execute("CREATE TABLE devices(id INTEGER)")
    assert backup.main(["--env", str(env / "none")]) == 0
    names = {p.name.split("-2")[0] for p in (env / "backups").glob("*.gz")}
    assert names == {"pms", "staysuite-room"}
