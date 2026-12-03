"""Alembic environment: migrations run inside the app (app.db.migrate) or from the command line."""
from alembic import context
from sqlalchemy import engine_from_config, pool

from staysuite_ledger.models import Base

config = context.config
target = Base.metadata


def run():
    conn = config.attributes.get("connection")
    if conn is not None:
        context.configure(connection=conn, target_metadata=target, render_as_batch=True, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = engine_from_config(config.get_section(config.config_ini_section) or {}, prefix="sqlalchemy.",
                                poolclass=pool.NullPool)
    with engine.connect() as c:
        context.configure(connection=c, target_metadata=target, render_as_batch=True, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
