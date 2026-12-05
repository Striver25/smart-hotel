"""Sync with Channex once: bookings in, then free rooms and rates out. The installer runs this every minute
(systemd timer staysuite-channex.timer). Does nothing when the channel manager is not set up.

    python -m app.channex_sync            # one sync, sending only what changed
    python -m app.channex_sync full       # send every day again (after a long outage, or if Channex looks wrong)
"""
import sys

from .config import Settings
from .db import make_engine, make_session_factory
from .services import branding
from .services.channex import ChannelManager, ChannexError


def main(argv: list[str]) -> int:
    s = Settings()
    if not (s.channex_api_key and s.channex_property_id):
        return 0
    db = make_session_factory(make_engine(s.database_url, run_migrations=False))()
    try:
        if not branding.load(db, s).on("channels"):
            return 0
        res = ChannelManager(db, s).sync(full=bool(argv and argv[0] == "full"))
        print(res.text())
        return 0
    except ChannexError as e:
        print(f"Channex: {e}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
