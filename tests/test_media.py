"""Offline tests for R2 signing, ownership, bounded transfers and legacy migration."""
import io
import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

import league_api as api
import main
import media_store as media
from migrate_media import migrate
from models import League, LeagueMember, LeagueSnipe, MediaTicket, Player, utc_now


class MediaTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, dict(R2_ACCOUNT_ID="a"*32, R2_BUCKET="test",
                                         R2_ACCESS_KEY_ID="example", R2_SECRET_ACCESS_KEY="example"))
        env.start()
        self.addCleanup(env.stop)
        media.client.cache_clear()
        self.addCleanup(media.client.cache_clear)
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        SQLModel.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        self.alice, self.bob, self.other = [Player(id=i, display_name=str(i)) for i in (1, 2, 3)]
        self.db.add_all([self.alice, self.bob, self.other, League(id=1, name="Test", join_code="T", creator_id=1),
                         LeagueMember(league_id=1, player_id=1), LeagueMember(league_id=1, player_id=2)])
        self.db.commit()

    def test_direct_upload_and_private_access(self):
        with self.assertRaises(HTTPException):
            api.prepare_photo(1, api.UploadInput(size=20), self.db, self.other)
        ticket = api.prepare_photo(1, api.UploadInput(size=20), self.db, self.alice)
        signed = parse_qs(urlsplit(ticket["uploadUrl"]).query)["X-Amz-SignedHeaders"][0].split(";")
        for header in ("content-length", "content-type", "if-none-match"):
            self.assertIn(header, signed)
        token = ticket["uploadId"]
        with self.assertRaises(HTTPException):
            media.claim(self.db, 1, 2, token)
        with self.assertRaises(HTTPException):
            media.claim(self.db, 2, 1, token)
        body = api.SnipeInput(uploadId=token, targetId=2, requestId="test")
        result = dict(ContentType="image/jpeg", ContentRange="bytes 0-2/20", Body=io.BytesIO(bytes.fromhex("ffd8ff")))
        with patch.object(media.client(), "get_object", return_value=result) as get:
            first = api.submit_snipe(1, body, self.db, self.alice)
            self.assertEqual(get.call_args.kwargs["Range"], "bytes=0-2")
            self.assertEqual(api.submit_snipe(1, body, self.db, self.alice)["id"], first["id"])
            get.assert_called_once()
        self.assertFalse(self.db.exec(select(MediaTicket)).all())
        self.assertTrue(self.db.get(LeagueSnipe, 1).photo_url.startswith("r2:proof/1/1/"))
        self.assertTrue(first["photoUrl"].startswith("/api/"))
        self.assertEqual(api.activity(1, self.db, self.alice), dict(last=1, challenges=0, votes=0))
        req = api.Request({"type": "http", "headers": []})
        with self.assertRaises(HTTPException):
            api.snipe_photo(1, 1, req, self.db, self.other)
        response = api.snipe_photo(1, 1, req, self.db, self.bob)
        self.assertIn("X-Amz-Signature=", response.headers["location"])
        self.assertIn("no-store", response.headers["cache-control"])
        api.delete_league(1, self.db, self.alice)
        self.assertEqual(self.db.exec(select(MediaTicket)).one().owner, 0)

    def test_paired_r2_upload_preview_and_cleanup(self):
        ticket = api.prepare_photo(1, api.UploadInput(size=500_000, thumbnailSize=40_000), self.db, self.alice)
        self.assertIn("/thumbnails/1/1/", ticket["thumbnailUploadUrl"])
        self.assertEqual(len(self.db.exec(select(MediaTicket)).all()), 2)
        def read_object(Key, **kwargs):
            size = 40_000 if Key.startswith("thumbnails/") else 500_000
            return dict(ContentType="image/jpeg", ContentRange=f"bytes 0-2/{size}",
                        Body=io.BytesIO(bytes.fromhex("ffd8ff")))
        body = api.SnipeInput(uploadId=ticket["uploadId"], targetId=2, requestId="paired")
        with patch.object(media.client(), "get_object", side_effect=read_object) as get:
            result = api.submit_snipe(1, body, self.db, self.alice)
            self.assertEqual(get.call_count, 2)
        self.assertFalse(self.db.exec(select(MediaTicket)).all())
        feed = api.feed(1, self.db, self.bob)
        self.assertEqual(feed[0]["thumbnailUrl"], result["photoUrl"] + "?thumbnail=true")
        self.assertEqual(result["thumbnailUrl"], feed[0]["thumbnailUrl"])
        req = api.Request({"type": "http", "headers": []})
        for preview, path in ((True, "/thumbnails/"), (False, "/proof/")):
            response = api.snipe_photo(1, 1, req, self.db, self.bob, thumbnail=preview)
            self.assertIn(path, response.headers["location"])
            with self.assertRaises(HTTPException) as denied:
                api.snipe_photo(1, 1, req, self.db, self.other, thumbnail=preview)
            self.assertEqual(denied.exception.status_code, 403)
        api.delete_league(1, self.db, self.alice)
        self.assertEqual({t.key.split("/")[0] for t in self.db.exec(select(MediaTicket))}, {"proof","thumbnails"})

    def test_failed_preview_keeps_tickets_for_retry(self):
        ticket = api.prepare_photo(1, api.UploadInput(size=300, thumbnailSize=40), self.db, self.alice)
        good = dict(ContentType="image/jpeg", ContentRange="bytes 0-2/300",
                    Body=io.BytesIO(bytes.fromhex("ffd8ff")))
        with patch.object(media.client(), "get_object", side_effect=[good, IOError()]), self.assertRaises(HTTPException):
            api.submit_snipe(1, api.SnipeInput(uploadId=ticket["uploadId"], targetId=2), self.db, self.alice)
        self.db.rollback()
        self.assertEqual(len(self.db.exec(select(MediaTicket)).all()), 2)
        self.assertFalse(self.db.exec(select(LeagueSnipe)).all())

    def test_local_preview_uses_distinct_bytes_and_cache_key(self):
        import base64
        with patch.object(media, "enabled", return_value=False):
            data = "data:image/jpeg;base64,"
            body = api.SnipeInput(targetId=2, photoUrl=data + base64.b64encode(b"full").decode(),
                                  thumbnailUrl=data + base64.b64encode(b"small").decode())
            api.submit_snipe(1, body, self.db, self.alice)
            req = api.Request({"type": "http", "headers": []})
            full = api.snipe_photo(1, 1, req, self.db, self.bob)
            small = api.snipe_photo(1, 1, req, self.db, self.bob, thumbnail=True)
            self.assertEqual((full.body, small.body), (b"full", b"small"))
            self.assertNotEqual(full.headers["etag"], small.headers["etag"])
        with self.assertRaises(ValueError):
            api.UploadInput(size=300, thumbnailSize=media.MAX_THUMBNAIL+1)

    def test_streaming_scores_across_batches(self):
        from models import Challenge
        for i in range(1, 604):
            self.db.add(LeagueSnipe(id=i, league_id=1, shooter_id=1, target_id=2))
            if i % 2 == 0:
                self.db.add(Challenge(snipe_id=i, challenger_id=2, kind="reverse",
                                      status="approved", reason="test"))
        self.db.commit()
        board = api.leaderboard(1, self.db, self.alice)
        self.assertEqual(board[0]["snipes"], 302)
        self.assertEqual(board[1]["timesSniped"], 302)
        feed = api.feed(1, self.db, self.alice)
        self.assertEqual(len(feed), 100)
        for hit in feed:
            self.assertEqual(hit["points"] > 0, int(hit["id"]) % 2 == 1)

    def test_bad_upload_and_expiration(self):
        token = media.prepare(self.db, 1, 1, 40)["uploadId"]
        with patch.object(media.client(), "get_object", return_value={
                "ContentType": "image/jpeg", "ContentRange": "bytes 0-2/41",
                "Body": io.BytesIO(bytes.fromhex("ffd8ff"))}), self.assertRaises(HTTPException):
            media.claim(self.db, 1, 1, token)
        ticket = self.db.exec(select(MediaTicket)).one()
        ticket.expires = utc_now() - timedelta(seconds=1)
        self.db.commit()
        with self.assertRaises(HTTPException):
            media.claim(self.db, 1, 1, token)
        with patch.object(media.client(), "delete_object") as delete:
            media.cleanup(self.engine)
            delete.assert_called_once()
        self.assertFalse(self.db.exec(select(MediaTicket)).all())

    def test_backfill_verifies_before_replacing(self):
        self.db.add(LeagueSnipe(id=1, league_id=1, shooter_id=1, target_id=2,
                                photo_url="data:image/jpeg;base64,YWJj"))
        self.db.commit()
        args = self.db, LeagueSnipe, LeagueSnipe.photo_url
        with patch.object(media.client(), "put_object") as put, patch.object(media.client(), "get_object") as get:
            self.assertEqual(migrate(*args), [1])
            put.assert_not_called()
            get.return_value = dict(ContentType="image/jpeg", Body=io.BytesIO(b"bad"))
            with self.assertRaises(RuntimeError):
                migrate(*args, apply=True)
            self.assertTrue(self.db.get(LeagueSnipe, 1).photo_url.startswith("data:"))
            get.return_value = dict(ContentType="image/jpeg", Body=io.BytesIO(b"abc"))
            migrate(*args, apply=True)
            self.assertEqual(migrate(*args), [])
            self.assertTrue(self.db.get(LeagueSnipe, 1).photo_url.startswith("r2:"))

    def test_size_limits_before_parsing(self):
        client = TestClient(main.app)
        for content in (b"x"*20000, iter([b"x"*10000, b"x"*10000])):
            result = client.post("/api/leagues/1/snipes", content=content, headers={"Content-Type":"application/json"})
            self.assertEqual(result.status_code, 413)
        with self.assertRaises(ValueError):
            api.UploadInput(size=media.MAX_PROOF+1)
        with self.assertRaises(HTTPException):
            api.submit_snipe(1, api.SnipeInput(targetId=2, photoUrl="data:image/jpeg;base64,YWJj"),
                             self.db, self.alice)
