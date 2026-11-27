"""Test databases: SQLite files by default; a fresh PostgreSQL database per test when TEST_PG is set,
e.g. TEST_PG=postgresql+psycopg://postgres@127.0.0.1:5433"""
import atexit
import os
import uuid

_created: list[str] = []


def _admin():
    import psycopg
    return psycopg.connect(os.environ["TEST_PG"].replace("postgresql+psycopg", "postgresql") + "/postgres", autocommit=True)


def fresh_url(tmp_path, name: str) -> str:
    if not os.getenv("TEST_PG"):
        return f"sqlite:///{tmp_path / (name + '.db')}"
    db = f"t_{name}_{uuid.uuid4().hex[:10]}"
    with _admin() as c:
        c.execute(f'CREATE DATABASE "{db}"')
    _created.append(db)
    return f"{os.environ['TEST_PG']}/{db}"


@atexit.register
def _drop_all():
    if _created and os.getenv("TEST_PG"):
        with _admin() as c:
            for db in _created:
                c.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
