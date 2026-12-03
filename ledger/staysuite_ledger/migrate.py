"""Database migrations from the command line.

    python -m staysuite_ledger.migrate                       # upgrade the database in LEDGER_DATABASE_URL to the latest version
    python -m staysuite_ledger.migrate current               # show the database's version
    python -m staysuite_ledger.migrate revision "add X"      # developers: write a new migration from model changes
"""
import sys

from alembic import command

from .config import Settings
from .db import alembic_config, make_engine


def main(argv: list[str]) -> None:
    url = Settings().database_url
    cfg = alembic_config(url)
    what = argv[0] if argv else "upgrade"
    if what == "upgrade":
        make_engine(url)
        print("Database is at the latest version")
    elif what == "current":
        command.current(cfg, verbose=True)
    elif what == "revision":
        command.revision(cfg, message=" ".join(argv[1:]) or "change", autogenerate=True)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
