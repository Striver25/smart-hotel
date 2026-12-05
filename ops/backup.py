"""Backups for iVision StaySuite: PMS, StaySuite Ledger, StaySuite Connect (Wi-Fi) and StaySuite Room.

    python ops/backup.py            # back up every database now (run nightly from Task Scheduler or cron)
    python ops/backup.py --test     # restore the newest backups into scratch databases and check them (monthly)

Settings (environment variables or a .env file in the folder you run it from):
    PMS_DATABASE_URL, LEDGER_DATABASE_URL   database addresses, as the servers use them
    ZC_DB_PATH                              StaySuite Connect's SQLite file (optional)
    RM_DB_PATH                              StaySuite Room's SQLite file (optional)
    BACKUP_DIR                              where backups go            (default: backups)
    BACKUP_OFFSITE_DIR                      second copy: another disk, a network share or a cloud-synced folder
    BACKUP_KEEP_DAYS                        how long to keep backups    (default: 30)
    RESTORE_TEST_URL                        PostgreSQL server address of an account allowed to create databases,
                                            used only for --test, e.g. postgresql://staysuite_restore:PASSWORD@127.0.0.1:5432
                                            (default: the database's own account)
    PG_BIN                                  folder with pg_dump/pg_restore if not on PATH,
                                            e.g. C:\\Program Files\\PostgreSQL\\16\\bin
Exit code 0 = all good; 1 = something failed (Task Scheduler and cron can alert on it).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

CHECKS = {  # tables that must exist and hold rows in a usable backup
    "pms": ["alembic_version", "rooms", "room_types", "staff_users"],
    "ledger": ["alembic_version", "accounts", "users"],
    "staysuite-connect": [],
    "staysuite-room": [],
}


def load_env(path: str = ".env") -> None:
    p = Path(path)
    if p.is_file():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    folder = Path(os.getenv("BACKUP_DIR", "backups"))
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "backup.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def tool(name: str) -> str:
    folder = os.getenv("PG_BIN")
    if folder:
        exe = Path(folder) / (name + (".exe" if os.name == "nt" else ""))
        return str(exe)
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} not found: install the PostgreSQL client tools or set PG_BIN")
    return found


def libpq(url: str) -> str:
    """SQLAlchemy address -> the form pg_dump understands."""
    return url.replace("postgresql+psycopg://", "postgresql://").replace("postgresql+psycopg2://", "postgresql://")


def targets() -> list[tuple[str, str]]:
    out = []
    for name, var in (("pms", "PMS_DATABASE_URL"), ("ledger", "LEDGER_DATABASE_URL")):
        if os.getenv(var):
            out.append((name, os.environ[var]))
    for name, var in (("staysuite-connect", "ZC_DB_PATH"), ("staysuite-room", "RM_DB_PATH")):
        # These services create their file when first switched on; until then there is nothing to back up.
        if os.getenv(var) and Path(os.environ[var]).exists():
            out.append((name, "sqlite:///" + os.environ[var]))
    return out


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sqlite_path(url: str) -> Path:
    return Path(url.split("sqlite:///", 1)[1])


def backup_one(name: str, url: str, folder: Path, stamp: str) -> Path:
    if url.startswith("postgresql"):
        out = folder / f"{name}-{stamp}.dump"
        r = subprocess.run([tool("pg_dump"), "--format=custom", "--no-owner", f"--file={out}", f"--dbname={libpq(url)}"],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"pg_dump failed: {r.stderr.strip()[:300]}")
    elif url.startswith("sqlite"):
        src = sqlite_path(url)
        if not src.is_file():
            raise RuntimeError(f"{src} does not exist")
        out = folder / f"{name}-{stamp}.sqlite.gz"
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "copy.sqlite"
            with sqlite3.connect(src) as s, sqlite3.connect(copy) as d:
                s.backup(d)                                   # consistent copy even while the server is running
            with open(copy, "rb") as f, gzip.open(out, "wb") as g:
                shutil.copyfileobj(f, g)
    else:
        raise RuntimeError(f"Unsupported database address for {name}")
    return out


def run_backup() -> bool:
    folder = Path(os.getenv("BACKUP_DIR", "backups"))
    folder.mkdir(parents=True, exist_ok=True)
    offsite = Path(os.environ["BACKUP_OFFSITE_DIR"]) if os.getenv("BACKUP_OFFSITE_DIR") else None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    ok = True
    if not targets():
        log("ERROR nothing to back up: set PMS_DATABASE_URL and/or LEDGER_DATABASE_URL")
        return False
    for name, url in targets():
        try:
            out = backup_one(name, url, folder, stamp)
            digest = sha256(out)
            entry = {"name": name, "file": out.name, "sha256": digest, "bytes": out.stat().st_size, "at": stamp}
            with open(folder / "manifest.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
            log(f"OK {name}: {out.name} ({out.stat().st_size / 1e6:.1f} MB)")
            if offsite:
                offsite.mkdir(parents=True, exist_ok=True)
                copy = offsite / out.name
                shutil.copy2(out, copy)
                if sha256(copy) != digest:
                    raise RuntimeError(f"off-site copy of {out.name} does not match")
                log(f"OK {name}: copied off site to {offsite}")
        except Exception as e:                                # one failure must not stop the others
            ok = False
            log(f"ERROR {name}: {e}")
    prune(folder)
    if offsite:
        prune(offsite)
    return ok


def prune(folder: Path) -> None:
    keep = int(os.getenv("BACKUP_KEEP_DAYS", "30"))
    cutoff = datetime.now() - timedelta(days=keep)
    for p in folder.glob("*-????????-??????.*"):
        try:
            when = datetime.strptime(p.name.rsplit("-", 2)[-2] + p.name.rsplit("-", 2)[-1][:6], "%Y%m%d%H%M%S")
        except ValueError:
            continue
        if when < cutoff:
            p.unlink()
            log(f"pruned {p.name} (older than {keep} days)")


def newest(folder: Path, name: str) -> Path | None:
    files = sorted(folder.glob(f"{name}-????????-??????.*"))
    return files[-1] if files else None


def counts_sqlite(path: Path, tables: list[str]) -> dict[str, int]:
    with sqlite3.connect(path) as c:
        have = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        return {t: (c.execute(f'select count(*) from "{t}"').fetchone()[0] if t in have else -1) for t in tables}


def counts_pg(url: str, tables: list[str]) -> dict[str, int]:
    import psycopg
    with psycopg.connect(libpq(url)) as c:
        out = {}
        for t in tables:
            exists = c.execute("select to_regclass(%s)", (t,)).fetchone()[0]
            out[t] = c.execute(f'select count(*) from "{t}"').fetchone()[0] if exists else -1
        return out


def restore_test() -> bool:
    """Restore each newest backup somewhere harmless and check the important tables are there and filled."""
    folder = Path(os.getenv("BACKUP_DIR", "backups"))
    ok = True
    for name, url in targets():
        f = newest(folder, name)
        if not f:
            log(f"ERROR restore test {name}: no backup found in {folder}")
            ok = False
            continue
        try:
            if f.suffix == ".dump":
                import psycopg
                scratch = f"restore_test_{name.replace('-', '_')}_{datetime.now():%Y%m%d%H%M%S}"
                admin = os.getenv("RESTORE_TEST_URL", "")
                base = libpq(admin).rstrip("/") if admin else libpq(url).rsplit("/", 1)[0]
                with psycopg.connect(base + "/postgres", autocommit=True) as c:
                    c.execute(f'CREATE DATABASE "{scratch}"')
                try:
                    r = subprocess.run([tool("pg_restore"), "--no-owner", f"--dbname={base}/{scratch}", str(f)],
                                       capture_output=True, text=True)
                    if r.returncode:
                        raise RuntimeError(f"pg_restore failed: {r.stderr.strip()[:300]}")
                    found = counts_pg(f"{base}/{scratch}", CHECKS[name])
                finally:
                    with psycopg.connect(base + "/postgres", autocommit=True) as c:
                        c.execute(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    db = Path(tmp) / "restored.sqlite"
                    with gzip.open(f, "rb") as g, open(db, "wb") as o:
                        shutil.copyfileobj(g, o)
                    found = counts_sqlite(db, CHECKS[name])
            bad = [t for t, n in found.items() if n <= 0]
            if bad:
                raise RuntimeError(f"tables missing or empty: {', '.join(bad)}")
            log(f"OK restore test {name}: {f.name} restores; " + ", ".join(f"{t} {n}" for t, n in found.items()))
        except Exception as e:
            ok = False
            log(f"ERROR restore test {name}: {e}")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Back up the StaySuite databases, or test the newest backups")
    ap.add_argument("--test", action="store_true", help="restore the newest backups into scratch databases and check them")
    ap.add_argument("--env", default=".env", help="settings file (default .env)")
    args = ap.parse_args(argv)
    load_env(args.env)
    ok = restore_test() if args.test else run_backup()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
