"""Backfill inline images in small batches. No writes unless --apply is specified."""
import argparse
import hashlib
import secrets

from sqlalchemy import func
from sqlmodel import Session, select

import media_store
from database import engine
from models import LeagueSnipe, Player


def migrate(session, model, column, *, apply=False, limit=25, after=0):
    # Select only IDs until an individual row is ready to be copied.
    ids = session.exec(select(model.id).where(
        model.id > after, column.startswith("data:image/")).order_by(model.id).limit(limit)).all()
    if not apply:
        return ids
    for row_id in ids:
        row = session.exec(select(model).where(model.id == row_id, column.startswith("data:image/"))
                           .with_for_update()).first()
        if row is None:
            session.rollback()
            continue
        mime, data = media_store.decode(getattr(row, column.key), 4_000_000)
        key = f"backfill/{model.__tablename__}/{row_id}/{secrets.token_hex(16)}"
        ref = media_store.put(key, mime, data)
        remote = media_store.client().get_object(**media_store.params(key))
        digest = hashlib.sha256()
        with remote["Body"] as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        if remote.get("ContentType") != mime or digest.digest() != hashlib.sha256(data).digest():
            session.rollback()
            raise RuntimeError(f"Verification failed for {key}. Original row preserved.")
        setattr(row, column.key, ref)
        session.commit()
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=25, choices=range(1, 501), metavar="1..500")
    parser.add_argument("--after", type=int, default=0)
    args = parser.parse_args()
    if args.apply and not media_store.enabled():
        parser.error("Set the four R2 settings first.")
    with Session(engine) as session:
        for model, column in ((LeagueSnipe, LeagueSnipe.photo_url), (Player, Player.avatar_url)):
            total = session.exec(select(func.count()).select_from(model).where(column.startswith("data:image/"))).one()
            print(f"{model.__tablename__}: {total} inline images")
            ids = migrate(session, model, column, apply=args.apply, limit=args.limit, after=args.after)
            print("Processed" if args.apply else "Dry run, candidates", ids)
