
from datetime import datetime, timezone
from sqlmodel import SQLModel, Field
from pydantic import NaiveDatetime

def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

class MediaTicket(SQLModel, table=True):
    """Unclaimed uploads and retired objects, both safe to remove after expiry."""
    __tablename__ = "media_tickets"

    key: str = Field(primary_key=True)
    owner: int = Field(index=True)
    size: int
    expires: NaiveDatetime = Field(index=True)


# Registered players
class Player(SQLModel, table=True):
    __tablename__ = "players"

    id: int | None = Field(default=None, primary_key=True)
    display_name: str
    avatar_url: str | None = None  # R2 reference or small local JPEG, served by GET /api/players/{id}/avatar


# Individual game sessions
class Game(SQLModel, table=True):
    __tablename__ = "games"

    id: int | None = Field(default=None, primary_key=True)
    status: str = "waiting"
    out_duration_seconds: int = 30


# Player status within each game
class GamePlayer(SQLModel, table=True):
    __tablename__ = "game_players"

    game_id: int = Field(foreign_key="games.id", primary_key=True)
    player_id: int = Field(foreign_key="players.id", primary_key=True)

    score: int = 0
    out_until: NaiveDatetime | None = None


# Record of each successful hit
class Snipe(SQLModel, table=True):
    __tablename__ = "snipes"

    id: int | None = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="games.id")
    shooter_id: int = Field(foreign_key="players.id")
    target_id: int = Field(foreign_key="players.id")
    created_at: NaiveDatetime = Field(default_factory=utc_now)
    request_id: str = Field(unique=True, index=True)


class PlayerSession(SQLModel, table=True):
    __tablename__ = "player_sessions"

    token_hash: str = Field(primary_key=True)
    player_id: int = Field(foreign_key="players.id", index=True)


class League(SQLModel, table=True):
    __tablename__ = "leagues"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    join_code: str = Field(unique=True, index=True)
    cooldown_minutes: int = 60
    points_per_snipe: int = 10
    shooter_cooldown_minutes: int = 0
    bounty_bonus_points: int = 0
    king_bonus_points: int = 0
    round_duration_days: float = 7.0  # no longer used; bounty_hours sets the rotation
    bounty_hours: float = 24.0  # how long each member stays the bounty
    headshot_bonus_points: int = 2
    challenge_votes: int = 1  # yes votes a challenge needs to pass
    creator_id: int | None = Field(default=None, foreign_key="players.id")
    created_at: NaiveDatetime = Field(default_factory=utc_now)


class LeagueMember(SQLModel, table=True):
    __tablename__ = "league_members"

    league_id: int = Field(foreign_key="leagues.id", primary_key=True)
    player_id: int = Field(foreign_key="players.id", primary_key=True)
    score: int = 0
    out_until: NaiveDatetime | None = None
    cooldown_until: NaiveDatetime | None = None


class LeagueSnipe(SQLModel, table=True):
    __tablename__ = "league_snipes"

    id: int | None = Field(default=None, primary_key=True)
    league_id: int = Field(foreign_key="leagues.id", index=True)
    shooter_id: int = Field(foreign_key="players.id")
    target_id: int = Field(foreign_key="players.id")
    request_id: str | None = Field(default=None, index=True)
    photo_url: str | None = None
    crosshair: str | None = None  # the shooter's crosshair as "style:color", drawn over the photo
    headshot: bool = False  # the app saw the crosshair on the target's head
    missed: bool = False  # the app saw nobody in the crosshair; counts only once a "hit" challenge passes
    created_at: NaiveDatetime = Field(default_factory=utc_now)


class SnipeThumbnail(SQLModel, table=True):
    """Only paired uploads have a preview. Existing snipes keep their original URL."""
    __tablename__ = "snipe_thumbnails"

    snipe_id: int = Field(foreign_key="league_snipes.id", primary_key=True)
    ref: str


class Account(SQLModel, table=True):
    __tablename__ = "accounts"

    id: int | None = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    password_hash: str
    player_id: int = Field(foreign_key="players.id", unique=True, index=True)
    failed_logins: int = 0
    locked_until: NaiveDatetime | None = None


class AccountSession(SQLModel, table=True):
    __tablename__ = "account_sessions"

    token_hash: str = Field(primary_key=True)
    account_id: int = Field(foreign_key="accounts.id", index=True)
    expires_at: NaiveDatetime


# Old one-approver challenges; copied into league_challenges on startup (see database.py).
class SnipeChallenge(SQLModel, table=True):
    __tablename__ = "snipe_challenges"

    snipe_id: int = Field(foreign_key="league_snipes.id", primary_key=True)
    challenger_id: int = Field(foreign_key="players.id")
    reason: str
    status: str = "pending"
    created_at: NaiveDatetime = Field(default_factory=utc_now)
    approved_by: int | None = Field(default=None, foreign_key="players.id")
    approved_at: NaiveDatetime | None = None


# A challenge to a snipe, settled by the league's vote. The target can ask for it to be
# reversed ("reverse") or for a headshot not to count ("no-headshot": the hit stands, the
# bonus goes); the shooter can ask for it to count as a headshot ("headshot"), or for a
# missed shot to count as a hit ("hit", sent along with the miss). The reason is optional.
class Challenge(SQLModel, table=True):
    __tablename__ = "league_challenges"

    id: int | None = Field(default=None, primary_key=True)
    snipe_id: int = Field(foreign_key="league_snipes.id", index=True)
    kind: str = "reverse"
    challenger_id: int = Field(foreign_key="players.id")
    reason: str
    status: str = "pending"  # pending or approved ("rejected" only from the old yes/no votes)
    headshot: bool = False  # a "hit" claim that says the miss was a headshot, too
    created_at: NaiveDatetime = Field(default_factory=utc_now)
    resolved_at: NaiveDatetime | None = None


# One yes vote per member on a challenge. (approve is always true now; older rows may be no votes.)
class ChallengeVote(SQLModel, table=True):
    __tablename__ = "challenge_votes"

    challenge_id: int = Field(foreign_key="league_challenges.id", primary_key=True)
    voter_id: int = Field(foreign_key="players.id", primary_key=True)
    approve: bool
    created_at: NaiveDatetime = Field(default_factory=utc_now)


# Every shot fired, hit or not. Starts the shooter cooldown and fixes the moment
# target immunity is judged at, however long the shooter takes to pick a target.
class LeagueShot(SQLModel, table=True):
    __tablename__ = "league_shots"

    request_id: str = Field(primary_key=True)
    league_id: int = Field(foreign_key="leagues.id", index=True)
    shooter_id: int = Field(foreign_key="players.id", index=True)
    fired_at: NaiveDatetime = Field(default_factory=utc_now)
    snipe_id: int | None = Field(default=None, foreign_key="league_snipes.id")
