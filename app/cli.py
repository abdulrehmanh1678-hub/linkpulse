"""Command line tool for managing API keys.

linkpulse create-key "my app"
linkpulse list-keys
linkpulse revoke-key lp_AbCdEf
"""

import argparse
import sys

from sqlalchemy import select

from app.config import Settings
from app.db import init_db, make_engine, make_sessionmaker
from app.models import ApiKey
from app.security import create_api_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="linkpulse", description="Manage LinkPulse API keys.")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-key", help="Create a new API key")
    create.add_argument("name", help="A label for the key, e.g. the app that uses it")
    sub.add_parser("list-keys", help="List API keys")
    revoke = sub.add_parser("revoke-key", help="Revoke a key by its prefix")
    revoke.add_argument("prefix", help="The key prefix shown by list-keys")
    args = parser.parse_args(argv)

    engine = make_engine(Settings().database_url)
    init_db(engine)
    with make_sessionmaker(engine)() as db:
        if args.command == "create-key":
            row, raw = create_api_key(db, args.name)
            print(f"Created key '{row.name}' ({row.prefix}...). Store it now, it is not shown again:")
            print(raw)
            return 0
        if args.command == "list-keys":
            keys = db.scalars(select(ApiKey).order_by(ApiKey.id)).all()
            if not keys:
                print("No API keys yet.")
            for key in keys:
                state = "revoked" if key.revoked else "active"
                print(f"{key.prefix}...  {state:8}  {key.created_at:%Y-%m-%d}  {key.name}")
            return 0
        matches = db.scalars(select(ApiKey).where(ApiKey.prefix == args.prefix)).all()
        if len(matches) != 1:
            print(f"Expected one key with prefix {args.prefix}, found {len(matches)}.", file=sys.stderr)
            return 1
        matches[0].revoked = True
        db.commit()
        print(f"Revoked {args.prefix}.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
