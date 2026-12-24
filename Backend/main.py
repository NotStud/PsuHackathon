import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import update
from sqlmodel import Session, select
from starlette.middleware.gzip import GZipMiddleware

import media_store
from database import create_db_and_tables, engine, get_session
from models import Player, Game, GamePlayer
from league_api import router
from auth import router as auth_router, current_player


async def cleanup_media():
    while True:
        try:
            await asyncio.to_thread(media_store.cleanup, engine)
        except Exception:
            logging.exception("Media cleanup failed, will retry")
        await asyncio.sleep(300)


class LimitBody:
    """Cap incoming bytes before JSON decoding, including chunked requests."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"].rstrip("/")
        limit = 16 * 1024
        if path.endswith("/snipes") and not media_store.enabled():
            limit = 900 * 1024  # Local-only Base64 proof + thumbnail and metadata
        elif path == "/api/me/avatar":
            limit = 96 * 1024
        size = dict(scope["headers"]).get(b"content-length", b"0")
        if not size.isdigit() or len(size) > 10 or int(size) > limit:
            return await JSONResponse({"detail": "Request too large."}, 413)(scope, receive, send)

        async def bounded():
            nonlocal limit
            message = await receive()
            limit -= len(message.get("body", b""))
            if limit < 0:
                raise HTTPException(413, "Request too large.")
            return message

        await self.app(scope, bounded, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    use_r2 = media_store.enabled()
    create_db_and_tables()
    worker = asyncio.create_task(cleanup_media()) if use_r2 else None
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


app = FastAPI(lifespan=lifespan)
app.include_router(auth_router)
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=4)
app.add_middleware(LimitBody)
app.include_router(router)


class BuiltAssets(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            # Vite includes a content hash in bundled filenames, including the camera WASM.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


UI_DIR = Path(__file__).resolve().parent.parent / "Front-End" / "dist"
if (UI_DIR / "assets").is_dir():
    app.mount("/assets", BuiltAssets(directory=UI_DIR / "assets"), name="assets")

SessionDep = Annotated[Session, Depends(get_session)]


@app.get("/")
def home():
    if not (UI_DIR / "index.html").is_file():
        raise HTTPException(503, "Build the UI with: cd Front-End && npm install && npm run build")
    return FileResponse(UI_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.post("/players", dependencies=[Depends(current_player)])
def create_player(name: str, session: SessionDep):
    name = name.strip()
    if not name or len(name) > 80:
        raise HTTPException(422, "Player name must contain 1–80 characters")
    player = Player(display_name=name)

    session.add(player)
    session.commit()
    session.refresh(player)

    return player


@app.get("/players", dependencies=[Depends(current_player)])
def get_players(session: SessionDep):
    return [dict(id=i, display_name=name) for i, name in session.exec(select(Player.id, Player.display_name))]


@app.post("/games", dependencies=[Depends(current_player)])
def create_game(session: SessionDep):
    game = Game(status="waiting", out_duration_seconds=30)

    session.add(game)
    session.commit()
    session.refresh(game)

    return game


@app.get("/games", dependencies=[Depends(current_player)])
def get_games(session: SessionDep):
    return session.exec(select(Game).order_by(Game.id.desc())).all()


@app.post("/games/{game_id}/players/{player_id}/increment", dependencies=[Depends(current_player)])
def increment_score(game_id: int, player_id: int, session: SessionDep):
    result = session.execute(
        update(GamePlayer)
        .where(GamePlayer.game_id == game_id, GamePlayer.player_id == player_id)
        .values(score=GamePlayer.score + 1)
    )
    if result.rowcount == 0:
        raise HTTPException(404, "Player is not in this game")
    session.commit()
    return session.get(GamePlayer, (game_id, player_id))


@app.post("/games/{game_id}/players/{player_id}/reset", dependencies=[Depends(current_player)])
def reset_score(game_id: int, player_id: int, session: SessionDep):
    player = session.get(GamePlayer, (game_id, player_id))
    if not player:
        raise HTTPException(404, "Player is not in this game")
    player.score = 0
    session.add(player)
    session.commit()
    session.refresh(player)
    return player


@app.post("/games/{game_id}/reset", dependencies=[Depends(current_player)])
def reset_scores(game_id: int, session: SessionDep):
    if not session.get(Game, game_id):
        raise HTTPException(404, "Game not found")
    session.execute(update(GamePlayer).where(GamePlayer.game_id == game_id).values(score=0))
    session.commit()
    return {"message": "All scores reset"}


@app.post("/games/{game_id}/join", dependencies=[Depends(current_player)])
def join_game(game_id: int, player_id: int, session: SessionDep):
    game = session.get(Game, game_id)
    player = session.get(Player, player_id)

    if not game or not player:
        raise HTTPException(404, "Game or player not found")

    if game.status != "waiting":
        raise HTTPException(400, "Game is not accepting players")

    existing = session.get(GamePlayer, (game_id, player_id))
    if existing:
        raise HTTPException(400, "Player already joined")

    game_player = GamePlayer(
        game_id=game_id,
        player_id=player_id
    )

    session.add(game_player)
    session.commit()
    session.refresh(game_player)

    return game_player


@app.get("/games/{game_id}/state", dependencies=[Depends(current_player)])
def game_state(game_id: int, session: SessionDep):
    game = session.get(Game, game_id)

    if not game:
        raise HTTPException(404, "Game not found")

    players = session.exec(
        select(GamePlayer).where(GamePlayer.game_id == game_id)
    ).all()

    return {
        "game": game,
        "players": players
    }


@app.get("/{path:path}")
def ui_route(path: str):
    if path.startswith(("api/", "players/", "games/")):
        raise HTTPException(404, "Not found")
    return home()
