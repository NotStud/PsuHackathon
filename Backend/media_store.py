"""Private R2 storage. Only locally generated keys can be signed or retired."""
import base64
import binascii
import os
import re
import secrets
from datetime import timedelta
from functools import lru_cache

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import Session, select

from models import MediaTicket, utc_now

MAX_PROOF = 600 * 1024
MAX_THUMBNAIL = 60 * 1024
SETTINGS = ("R2_ACCOUNT_ID", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")


def enabled():
    values = [os.getenv(name, "").strip() for name in SETTINGS]
    if not any(values):
        return False
    if not all(values) or not re.fullmatch("[a-fA-F0-9]{32}", values[0]):
        raise RuntimeError("Set all four R2 settings including a valid account ID, or leave all blank.")
    return True


@lru_cache(maxsize=1)
def client():
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3", endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto",
        config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=5,
                      retries={"total_max_attempts": 2}, request_checksum_calculation="when_required"),
    )


def params(key):
    if not enabled():
        raise HTTPException(503, "Media storage is unavailable.")
    return {"Bucket": os.environ["R2_BUCKET"], "Key": key}


def download(reference):
    obj = params(reference[3:])
    return client().generate_presigned_url("get_object", Params=obj, ExpiresIn=300)


def prepare(session, league_id, player_id, size, thumbnail_size=None):
    if not enabled():
        return {"uploadUrl": None}
    pending = session.exec(select(func.count()).select_from(MediaTicket).where(
        MediaTicket.owner == player_id, MediaTicket.key.startswith("proof/"), MediaTicket.expires > utc_now())).one()
    if pending >= 8:
        raise HTTPException(429, "Too many unfinished uploads. Try again later.")
    token = secrets.token_hex(16)
    expires = utc_now() + timedelta(minutes=15)

    def issue(folder, length):
        key = f"{folder}/{league_id}/{player_id}/{token}.jpg"
        session.add(MediaTicket(key=key, owner=player_id, size=length, expires=expires))
        return client().generate_presigned_url("put_object", Params={
            **params(key), "ContentLength": length, "ContentType": "image/jpeg", "IfNoneMatch": "*",
        }, ExpiresIn=180)

    result = {"uploadUrl": issue("proof", size), "uploadId": token}
    if thumbnail_size is not None:
        result["thumbnailUploadUrl"] = issue("thumbnails", thumbnail_size)
    session.commit()
    return result


def claim(session, league_id, player_id, token, *, thumbnail=False):
    # The same transaction saves the snipe and consumes both one-use tickets.
    folder = "thumbnails" if thumbnail else "proof"
    key = f"{folder}/{league_id}/{player_id}/{token}.jpg"
    ticket = session.exec(select(MediaTicket).where(MediaTicket.key == key).with_for_update()).first()
    if thumbnail and ticket is None:
        return None  # Clients from before paired uploads have no second ticket.
    if not ticket or ticket.owner != player_id or ticket.expires <= utc_now():
        raise HTTPException(422, "Invalid or expired photo upload.")
    obj = params(key)
    try:
        result = client().get_object(**obj, Range="bytes=0-2")
        with result["Body"] as body:
            prefix = body.read(3)
    except Exception as exc:
        raise HTTPException(503, "Could not verify the photo. Please retry.") from exc
    if (result.get("ContentRange") != f"bytes 0-2/{ticket.size}"
            or result.get("ContentType") != "image/jpeg" or prefix != bytes.fromhex("ffd8ff")):
        raise HTTPException(422, "Expected a JPEG of the declared size.")
    session.delete(ticket)
    return "r2:" + key


def decode(data, limit):
    header, _, payload = data.partition(",")
    mime = header.removeprefix("data:").removesuffix(";base64")
    if mime not in ("image/jpeg", "image/png", "image/webp", "image/gif") or header != f"data:{mime};base64":
        raise HTTPException(422, "Unsupported image format.")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "Invalid image data.") from exc
    if not raw or len(raw) > limit:
        raise HTTPException(413, "Invalid image size.")
    return mime, raw


def put(key, mime, raw):
    obj = params(key)
    try:
        client().put_object(**obj, Body=raw, ContentType=mime, IfNoneMatch="*")
    except Exception as exc:
        raise HTTPException(503, "Unable to store photo.") from exc
    return "r2:" + key


def retire(session, ref):
    if ref and ref.startswith("r2:"):
        # Wait until even an outstanding write URL has expired.
        session.add(MediaTicket(key=ref[3:], owner=0, size=0, expires=utc_now()+timedelta(minutes=10)))


def cleanup(engine):
    # Bound work per run. Failed deletes stay queued for a later attempt.
    with Session(engine) as session:
        keys = session.exec(select(MediaTicket.key).where(
            MediaTicket.expires < utc_now()).order_by(MediaTicket.expires).limit(50)).all()
        session.commit()
        for key in keys:
            ticket = session.exec(select(MediaTicket).where(
                MediaTicket.key == key, MediaTicket.expires < utc_now()).with_for_update()).first()
            if ticket:
                client().delete_object(**params(key))
                session.delete(ticket)
            session.commit()
