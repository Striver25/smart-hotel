"""The database structure comes from migrations. If a model changes without a migration, this test fails:
add one with  python -m staysuite_ledger.migrate revision "what changed"."""
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from staysuite_ledger.db import make_engine
from staysuite_ledger.models import Base
from tests.dburl import fresh_url


def test_models_match_migrations(tmp_path):
    engine = make_engine(fresh_url(tmp_path, "mig"))
    with engine.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
    assert diff == [], f"Models changed without a migration: {diff}"


def test_pilot_database_made_before_migrations_is_adopted(tmp_path):
    url = fresh_url(tmp_path, "old")
    old = create_engine(url)                          # a pilot database as made before migrations: the baseline
    from alembic import command                       # structure, with no version record
    from staysuite_ledger.db import alembic_config
    with old.begin() as conn:
        cfg = alembic_config(url)
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0001")
        conn.exec_driver_sql("DROP TABLE alembic_version")
    old.dispose()
    engine = make_engine(url)
    assert "alembic_version" in inspect(engine).get_table_names()
    with engine.connect() as c:
        assert MigrationContext.configure(c).get_current_revision() is not None
