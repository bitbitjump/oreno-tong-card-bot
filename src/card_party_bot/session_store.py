from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
from typing import Any

from .cards import Card
from .bluff import BluffGame
from .games import (
    BigTwoGame,
    CardGame,
    CheatGame,
    NinetyNineGame,
    OldMaidGame,
    Phase,
    Player,
    classify_big_two,
)
from .godfield import GodfieldGame
from .tarot import DrawnTarot, SpreadPosition, TAROT_CARDS, TarotSession, TarotSpread
from .werewolf import Role, WerewolfGame, WerewolfPhase, WerewolfRules
from .uno import UnoCard, UnoGame


def default_database_path() -> Path:
    configured = os.getenv("CARD_BOT_DB_PATH")
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[2] / "data" / "card_bot.sqlite3"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _card(card: Card) -> str:
    return card.code


def _cards(cards: list[Card]) -> list[str]:
    return [_card(card) for card in cards]


def _parse_card(code: str) -> Card:
    return Card(int(code[:-1]), code[-1])


def _parse_cards(codes: list[str]) -> list[Card]:
    return [_parse_card(code) for code in codes]


def _uno_card(card: UnoCard) -> dict[str, Any]:
    return {"color": card.color, "symbol": card.symbol, "serial": card.serial}


def _uno_cards(cards: list[UnoCard]) -> list[dict[str, Any]]:
    return [_uno_card(card) for card in cards]


def _parse_uno_card(item: dict[str, Any]) -> UnoCard:
    return UnoCard(item.get("color"), str(item["symbol"]), int(item["serial"]))


def _parse_uno_cards(items: list[dict[str, Any]]) -> list[UnoCard]:
    return [_parse_uno_card(item) for item in items]


def _players(players: list[Player]) -> list[dict[str, Any]]:
    return [{"user_id": player.user_id, "name": player.name} for player in players]


def _parse_players(items: list[dict[str, Any]]) -> list[Player]:
    return [Player(int(item["user_id"]), str(item["name"])) for item in items]


def serialize_game(game: CardGame | UnoGame) -> tuple[str, dict[str, Any]]:
    if isinstance(game, UnoGame):
        return f"uno_{game.mode}", {
            "host_id": game.host_id,
            "mode": game.mode,
            "draw_stacking": game.draw_stacking,
            "cross_stacking": game.cross_stacking,
            "draw_to_play": game.draw_to_play,
            "challenge_enabled": game.challenge_enabled,
            "penalty": game.penalty,
            "players": _players(game.players),
            "hands": {str(uid): _uno_cards(hand) for uid, hand in game.hands.items()},
            "phase": game.phase.value,
            "turn_index": game.turn_index,
            "direction": game.direction,
            "draw_pile": _uno_cards(game.draw_pile),
            "discard_pile": _uno_cards(game.discard_pile),
            "current_color": game.current_color,
            "pending_draw_count": game.pending_draw_count,
            "pending_draw_type": game.pending_draw_type,
            "wdf_player_id": game.wdf_player_id,
            "wdf_target_id": game.wdf_target_id,
            "wdf_had_color": game.wdf_had_color,
            "uno_candidate_id": game.uno_candidate_id,
            "uno_declared": game.uno_declared,
            "false_uno_caller_id": game.false_uno_caller_id,
            "drawn_card_uid": game.drawn_card_uid,
            "needs_initial_color": game.needs_initial_color,
            "winner_id": game.winner_id,
            "loser_id": game.loser_id,
            "log": list(game.log),
        }
    common: dict[str, Any] = {
        "host_id": game.host_id,
        "players": _players(game.players),
        "hands": {str(user_id): _cards(hand) for user_id, hand in game.hands.items()},
        "phase": game.phase.value,
        "turn_index": game.turn_index,
        "log": list(game.log),
    }
    if isinstance(game, BigTwoGame):
        return "big_two", {
            **common,
            "include_jokers": game.include_jokers,
            "allow_triples": game.allow_triples,
            "current_cards": _cards(game.current_cards),
            "last_player_id": game.last_player_id,
            "pass_count": game.pass_count,
            "first_play": game.first_play,
            "winner_id": game.winner_id,
        }
    if isinstance(game, OldMaidGame):
        return "old_maid", {
            **common,
            "turn_token": game.turn_token,
            "loser_id": game.loser_id,
            "discarded_pairs": game.discarded_pairs,
        }
    if isinstance(game, CheatGame):
        return "cheat_same" if game.mode == "same" else "cheat_sequence", {
            **common,
            "mode": game.mode,
            "pile": _cards(game.pile),
            "last_play_cards": _cards(game.last_play_cards),
            "claim_rank": game.claim_rank,
            "last_claimant_id": game.last_claimant_id,
            "awaiting_challenge": game.awaiting_challenge,
            "passed_ids": list(game.passed_ids),
            "pending_winner_id": game.pending_winner_id,
            "winner_id": game.winner_id,
            "turn_token": game.turn_token,
        }
    if isinstance(game, NinetyNineGame):
        return "ninety_nine_party" if game.party_mode else "ninety_nine", {
            **common,
            "hand_size": game.hand_size,
            "starting_total": game.starting_total,
            "include_jokers": game.include_jokers,
            "party_mode": game.party_mode,
            "direction": game.direction,
            "total": game.total,
            "draw_pile": _cards(game.draw_pile),
            "discard_pile": _cards(game.discard_pile),
            "top_card": _card(game.top_card) if game.top_card else None,
            "eliminated_ids": list(game.eliminated_ids),
            "winner_id": game.winner_id,
        }
    if isinstance(game, BluffGame):
        return f"bluff_{game.mode}", {
            **common,
            "mode": game.mode,
            "russian_roulette": game.russian_roulette,
            "text_punishment": game.text_punishment,
            "failure_limit": game.failure_limit,
            "pile": _cards(game.pile),
            "discard_pile": _cards(game.discard_pile),
            "last_play_cards": _cards(game.last_play_cards),
            "last_claim": {str(rank): count for rank, count in game.last_claim.items()},
            "last_claimant_id": game.last_claimant_id,
            "awaiting_challenge": game.awaiting_challenge,
            "pending_winner_id": game.pending_winner_id,
            "winner_id": game.winner_id,
            "loser_id": game.loser_id,
            "eliminated_ids": list(game.eliminated_ids),
            "failure_chances": {str(uid): value for uid, value in game.failure_chances.items()},
            "fixed_rank": game.fixed_rank,
            "organized": game.organized,
            "responsibility_id": game.responsibility_id,
            "roulette_queue": list(game.roulette_queue),
            "roulette_deaths": list(game.roulette_deaths),
            "armed": game.armed,
            "pending_truthful": game.pending_truthful,
            "pending_double_joker": game.pending_double_joker,
            "turn_token": game.turn_token,
        }
    raise TypeError(f"Unsupported game: {type(game)!r}")


def deserialize_game(game_type: str, state: dict[str, Any]) -> CardGame | UnoGame:
    if game_type.startswith("uno_"):
        game = UnoGame(
            int(state["host_id"]),
            mode=str(state.get("mode", game_type.removeprefix("uno_"))),
            draw_stacking=bool(state.get("draw_stacking", True)),
            cross_stacking=bool(state.get("cross_stacking", False)),
            draw_to_play=bool(state.get("draw_to_play", True)),
            challenge_enabled=bool(state.get("challenge_enabled", True)),
            penalty=int(state.get("penalty", 2)),
        )
        game.players = _parse_players(state["players"])
        game.hands = {
            int(uid): _parse_uno_cards(cards) for uid, cards in state["hands"].items()
        }
        game.phase = Phase(state["phase"])
        game.turn_index = int(state["turn_index"])
        game.direction = int(state["direction"])
        game.draw_pile = _parse_uno_cards(state["draw_pile"])
        game.discard_pile = _parse_uno_cards(state["discard_pile"])
        game.current_color = state["current_color"]
        game.pending_draw_count = int(state["pending_draw_count"])
        game.pending_draw_type = state["pending_draw_type"]
        game.wdf_player_id = state["wdf_player_id"]
        game.wdf_target_id = state["wdf_target_id"]
        game.wdf_had_color = state["wdf_had_color"]
        game.uno_candidate_id = state["uno_candidate_id"]
        game.uno_declared = bool(state["uno_declared"])
        game.false_uno_caller_id = state.get("false_uno_caller_id")
        game.drawn_card_uid = state["drawn_card_uid"]
        game.needs_initial_color = bool(state["needs_initial_color"])
        game.winner_id = state["winner_id"]
        game.loser_id = state["loser_id"]
        game.log = [str(item) for item in state["log"]]
        return game
    if game_type == "big_two":
        game: CardGame = BigTwoGame(
            int(state["host_id"]),
            include_jokers=bool(state["include_jokers"]),
            allow_triples=bool(state.get("allow_triples", True)),
        )
    elif game_type == "old_maid":
        game = OldMaidGame(int(state["host_id"]))
    elif game_type in {"cheat_same", "cheat_sequence"}:
        game = CheatGame(
            int(state["host_id"]),
            mode=str(state.get("mode", "same" if game_type == "cheat_same" else "sequence")),
        )
    elif game_type in {"ninety_nine", "ninety_nine_party"}:
        game = NinetyNineGame(
            int(state["host_id"]),
            hand_size=int(state["hand_size"]),
            starting_total=int(state["starting_total"]),
            include_jokers=bool(state["include_jokers"]),
            party_mode=bool(state.get("party_mode", game_type == "ninety_nine_party")),
        )
    elif game_type in {"bluff_free", "bluff_fixed"}:
        game = BluffGame(
            int(state["host_id"]),
            mode=str(state.get("mode", game_type.removeprefix("bluff_"))),
            russian_roulette=bool(state.get("russian_roulette", False)),
            text_punishment=bool(state.get("text_punishment", False)),
            failure_limit=int(state.get("failure_limit", 3)),
        )
    else:
        raise ValueError(f"Unknown game type: {game_type}")

    game.players = _parse_players(state["players"])
    game.hands = {
        int(user_id): _parse_cards(cards) for user_id, cards in state["hands"].items()
    }
    game.phase = Phase(state["phase"])
    game.turn_index = int(state["turn_index"])
    game.log = [str(item) for item in state["log"]]

    if isinstance(game, BigTwoGame):
        game.current_cards = _parse_cards(state["current_cards"])
        game.current_combo = (
            classify_big_two(game.current_cards) if game.current_cards else None
        )
        game.last_player_id = state["last_player_id"]
        game.pass_count = int(state["pass_count"])
        game.first_play = bool(state["first_play"])
        game.winner_id = state["winner_id"]
    elif isinstance(game, OldMaidGame):
        game.turn_token = int(state["turn_token"])
        game.loser_id = state["loser_id"]
        game.discarded_pairs = int(state["discarded_pairs"])
    elif isinstance(game, CheatGame):
        game.pile = _parse_cards(state["pile"])
        game.last_play_cards = _parse_cards(state["last_play_cards"])
        game.claim_rank = state["claim_rank"]
        game.last_claimant_id = state["last_claimant_id"]
        game.awaiting_challenge = bool(state["awaiting_challenge"])
        game.passed_ids = {int(item) for item in state["passed_ids"]}
        game.pending_winner_id = state["pending_winner_id"]
        game.winner_id = state["winner_id"]
        game.turn_token = int(state["turn_token"])
    elif isinstance(game, NinetyNineGame):
        assert isinstance(game, NinetyNineGame)
        game.direction = int(state["direction"])
        game.total = int(state["total"])
        game.draw_pile = _parse_cards(state["draw_pile"])
        game.discard_pile = _parse_cards(state["discard_pile"])
        game.top_card = _parse_card(state["top_card"]) if state["top_card"] else None
        game.eliminated_ids = [int(item) for item in state["eliminated_ids"]]
        game.winner_id = state["winner_id"]
    else:
        assert isinstance(game, BluffGame)
        game.pile = _parse_cards(state["pile"])
        game.discard_pile = _parse_cards(state.get("discard_pile", []))
        game.last_play_cards = _parse_cards(state["last_play_cards"])
        game.last_claim = {int(rank): int(count) for rank, count in state["last_claim"].items()}
        game.last_claimant_id = state["last_claimant_id"]
        game.awaiting_challenge = bool(state["awaiting_challenge"])
        game.pending_winner_id = state["pending_winner_id"]
        game.winner_id = state["winner_id"]
        game.loser_id = state["loser_id"]
        game.eliminated_ids = [int(item) for item in state["eliminated_ids"]]
        game.failure_chances = {
            int(uid): int(value) for uid, value in state["failure_chances"].items()
        }
        game.fixed_rank = state["fixed_rank"]
        game.organized = bool(state["organized"])
        game.responsibility_id = state["responsibility_id"]
        game.roulette_queue = [int(item) for item in state["roulette_queue"]]
        game.roulette_deaths = [int(item) for item in state.get("roulette_deaths", [])]
        game.armed = bool(state["armed"])
        game.pending_truthful = state["pending_truthful"]
        game.pending_double_joker = bool(state["pending_double_joker"])
        game.turn_token = int(state["turn_token"])
    return game


def serialize_werewolf(game: WerewolfGame) -> dict[str, Any]:
    return {
        "host_id": game.host_id,
        "rules": {
            "forest_mode": game.rules.forest_mode,
            "wolf_tie": game.rules.wolf_tie,
            "seer_mode": game.rules.seer_mode,
            "last_words": game.rules.last_words,
        },
        "players": _players(game.players),
        "roles": {str(uid): role.value for uid, role in game.roles.items()},
        "alive_ids": list(game.alive_ids),
        "phase": game.phase.value,
        "day_number": game.day_number,
        "wolf_votes": {str(uid): target for uid, target in game.wolf_votes.items()},
        "wolf_revote_targets": (
            None if game.wolf_revote_targets is None else list(game.wolf_revote_targets)
        ),
        "wolf_target_id": game.wolf_target_id,
        "seer_target_id": game.seer_target_id,
        "seer_history": [list(item) for item in game.seer_history],
        "witch_action": game.witch_action,
        "witch_target_id": game.witch_target_id,
        "witch_antidote_used": game.witch_antidote_used,
        "witch_poison_used": game.witch_poison_used,
        "pending_deaths": list(game.pending_deaths),
        "public_deaths": list(game.public_deaths),
        "hunter_queue": list(game.hunter_queue),
        "hunter_triggered": list(game.hunter_triggered),
        "last_words_pending": list(game.last_words_pending),
        "last_words_used": list(game.last_words_used),
        "day_votes": {str(uid): target for uid, target in game.day_votes.items()},
        "winner": game.winner,
        "log": list(game.log),
    }


def deserialize_werewolf(state: dict[str, Any]) -> WerewolfGame:
    raw_rules = state["rules"]
    game = WerewolfGame(
        int(state["host_id"]),
        WerewolfRules(
            forest_mode=bool(raw_rules["forest_mode"]),
            wolf_tie=str(raw_rules["wolf_tie"]),
            seer_mode=str(raw_rules["seer_mode"]),
            last_words=bool(raw_rules["last_words"]),
        ),
    )
    game.players = _parse_players(state["players"])
    game.roles = {int(uid): Role(role) for uid, role in state["roles"].items()}
    game.alive_ids = {int(uid) for uid in state["alive_ids"]}
    game.phase = WerewolfPhase(state["phase"])
    game.day_number = int(state["day_number"])
    game.wolf_votes = {int(uid): int(target) for uid, target in state["wolf_votes"].items()}
    raw_revote = state["wolf_revote_targets"]
    game.wolf_revote_targets = None if raw_revote is None else {int(uid) for uid in raw_revote}
    game.wolf_target_id = state["wolf_target_id"]
    game.seer_target_id = state["seer_target_id"]
    game.seer_history = [
        (int(day), int(target), str(result))
        for day, target, result in state["seer_history"]
    ]
    game.witch_action = state["witch_action"]
    game.witch_target_id = state["witch_target_id"]
    game.witch_antidote_used = bool(state["witch_antidote_used"])
    game.witch_poison_used = bool(state["witch_poison_used"])
    game.pending_deaths = [int(uid) for uid in state["pending_deaths"]]
    game.public_deaths = [int(uid) for uid in state["public_deaths"]]
    game.hunter_queue = [int(uid) for uid in state["hunter_queue"]]
    game.hunter_triggered = {int(uid) for uid in state["hunter_triggered"]}
    game.last_words_pending = [int(uid) for uid in state["last_words_pending"]]
    game.last_words_used = {int(uid) for uid in state["last_words_used"]}
    game.day_votes = {int(uid): int(target) for uid, target in state["day_votes"].items()}
    game.winner = state["winner"]
    game.log = [str(item) for item in state["log"]]
    return game


def serialize_tarot(reading: TarotSession) -> dict[str, Any]:
    return {
        "owner_id": reading.owner_id,
        "spread": {
            "id": reading.spread.id,
            "name": reading.spread.name,
            "layout": reading.spread.layout,
            "positions": [
                {"name": position.name, "description": position.description}
                for position in reading.spread.positions
            ],
        },
        "question": reading.question,
        "use_reversals": reading.use_reversals,
        "major_only": reading.major_only,
        "deck": [card.id for card in reading.deck],
        "drawn": [
            {"card_id": item.card.id, "reversed": item.reversed}
            for item in reading.drawn
        ],
        "started": reading.started,
        "completed": reading.completed,
    }


def deserialize_tarot(state: dict[str, Any]) -> TarotSession:
    raw_spread = state["spread"]
    spread = TarotSpread(
        str(raw_spread["id"]),
        str(raw_spread["name"]),
        tuple(
            SpreadPosition(str(item["name"]), str(item["description"]))
            for item in raw_spread["positions"]
        ),
        str(raw_spread["layout"]),
    )
    reading = TarotSession(
        int(state["owner_id"]),
        spread,
        state["question"],
        bool(state["use_reversals"]),
        bool(state["major_only"]),
    )
    by_id = {card.id: card for card in TAROT_CARDS}
    reading.deck = [by_id[card_id] for card_id in state["deck"]]
    reading.drawn = [
        DrawnTarot(by_id[item["card_id"]], bool(item["reversed"]))
        for item in state["drawn"]
    ]
    reading.started = bool(state["started"])
    reading.completed = bool(state["completed"])
    return reading


@dataclass(frozen=True, slots=True)
class StoredSession:
    channel_id: int
    guild_id: int
    session_type: str
    game_type: str
    owner_id: int
    thread_id: int | None
    message_id: int | None
    order_message_id: int | None
    confirming: bool
    ready_ids: tuple[int, ...]
    state: dict[str, Any]
    created_at: str
    updated_at: str
    last_activity_at: str


@dataclass(frozen=True, slots=True)
class AdminAccess:
    guild_id: int
    user_id: int
    expires_at: str


@dataclass(frozen=True, slots=True)
class UnoPunishment:
    guild_id: int
    channel_id: int
    loser_id: int
    text: str
    position: str
    active: bool


class SessionStore:
    """Durable game state shared by restarts and future request runtimes."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.database_url = "" if path is not None else os.getenv("DATABASE_URL", "").strip()
        self.uses_postgres = self.database_url.startswith(("postgres://", "postgresql://"))
        self.path = Path(path) if path is not None else default_database_path()
        if not self.uses_postgres:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _initialize(self) -> None:
        table_sql = """
                CREATE TABLE IF NOT EXISTS game_sessions (
                    channel_id BIGINT PRIMARY KEY,
                    guild_id BIGINT NOT NULL,
                    session_type TEXT NOT NULL,
                    game_type TEXT NOT NULL,
                    owner_id BIGINT NOT NULL,
                    thread_id BIGINT,
                    message_id BIGINT,
                    order_message_id BIGINT,
                    confirming BOOLEAN NOT NULL DEFAULT FALSE,
                    ready_ids TEXT NOT NULL DEFAULT '[]',
                    state_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_activity_at TEXT NOT NULL
                )
                """
        index_sql = """
                CREATE INDEX IF NOT EXISTS idx_game_sessions_guild
                ON game_sessions(guild_id, status)
                """
        module_sql = """
                CREATE TABLE IF NOT EXISTS guild_modules (
                    guild_id BIGINT NOT NULL,
                    module_key TEXT NOT NULL,
                    enabled BOOLEAN NOT NULL,
                    updated_by BIGINT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (guild_id, module_key)
                )
                """
        admin_sql = """
                CREATE TABLE IF NOT EXISTS admin_links (
                    token_hash TEXT PRIMARY KEY,
                    guild_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
                """
        punishment_sql = """
                CREATE TABLE IF NOT EXISTS uno_punishments (
                    guild_id BIGINT NOT NULL,
                    channel_id BIGINT NOT NULL,
                    loser_id BIGINT NOT NULL,
                    text TEXT NOT NULL,
                    position TEXT NOT NULL,
                    active BOOLEAN NOT NULL DEFAULT FALSE,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (channel_id, loser_id)
                )
                """
        closed_thread_sql = """
                CREATE TABLE IF NOT EXISTS closed_game_threads (
                    channel_id BIGINT PRIMARY KEY,
                    guild_id BIGINT NOT NULL,
                    owner_id BIGINT NOT NULL,
                    closed_at TEXT NOT NULL
                )
                """
        with self._connection() as connection:
            connection.execute(table_sql)
            connection.execute(index_sql)
            connection.execute(module_sql)
            connection.execute(admin_sql)
            connection.execute(punishment_sql)
            connection.execute(closed_thread_sql)

    def _sql(self, query: str) -> str:
        if self.uses_postgres:
            return query.replace("?", "%s")
        return query

    def _connect(self):
        if self.uses_postgres:
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError as error:
                raise RuntimeError(
                    "使用 DATABASE_URL 時需要安裝 psycopg；請重新安裝專案相依套件。"
                ) from error
            return psycopg.connect(self.database_url, row_factory=dict_row)

        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def save_table(
        self,
        *,
        channel_id: int,
        guild_id: int,
        game: CardGame | UnoGame,
        thread_id: int | None,
        message_id: int | None,
        order_message_id: int | None,
        confirming: bool,
        ready_ids: set[int],
    ) -> None:
        game_type, state = serialize_game(game)
        self._upsert(
            channel_id=channel_id,
            guild_id=guild_id,
            session_type="uno" if isinstance(game, UnoGame) else "poker",
            game_type=game_type,
            owner_id=game.host_id,
            thread_id=thread_id,
            message_id=message_id,
            order_message_id=order_message_id,
            confirming=confirming,
            ready_ids=ready_ids,
            state=state,
            status=game.phase.value,
        )

    def save_tarot(
        self,
        *,
        channel_id: int,
        guild_id: int,
        reading: TarotSession,
        thread_id: int | None,
        message_id: int | None,
    ) -> None:
        status = "finished" if reading.completed else "playing" if reading.started else "lobby"
        self._upsert(
            channel_id=channel_id,
            guild_id=guild_id,
            session_type="tarot",
            game_type=f"tarot_{reading.spread.id}",
            owner_id=reading.owner_id,
            thread_id=thread_id,
            message_id=message_id,
            order_message_id=None,
            confirming=False,
            ready_ids=set(),
            state=serialize_tarot(reading),
            status=status,
        )

    def save_werewolf(
        self,
        *,
        channel_id: int,
        guild_id: int,
        game: WerewolfGame,
        parent_channel_id: int,
        message_id: int | None,
        private_thread_ids: dict[int, int],
        wolf_thread_id: int | None,
        morgue_thread_id: int | None,
        confirming: bool,
        ready_ids: set[int],
    ) -> None:
        state = serialize_werewolf(game)
        state["_discord"] = {
            "parent_channel_id": parent_channel_id,
            "private_thread_ids": {
                str(user_id): thread_id
                for user_id, thread_id in private_thread_ids.items()
            },
            "wolf_thread_id": wolf_thread_id,
            "morgue_thread_id": morgue_thread_id,
        }
        self._upsert(
            channel_id=channel_id,
            guild_id=guild_id,
            session_type="werewolf",
            game_type="werewolf_forest" if game.rules.forest_mode else "werewolf_basic",
            owner_id=game.host_id,
            thread_id=channel_id,
            message_id=message_id,
            order_message_id=None,
            confirming=confirming,
            ready_ids=ready_ids,
            state=state,
            status=game.phase.value,
        )

    def save_godfield(
        self,
        *,
        channel_id: int,
        guild_id: int,
        game: GodfieldGame,
        thread_id: int | None,
        message_id: int | None,
        confirming: bool,
        ready_ids: set[int],
    ) -> None:
        self._upsert(
            channel_id=channel_id,
            guild_id=guild_id,
            session_type="godfield",
            game_type="godfield_core",
            owner_id=game.host_id,
            thread_id=thread_id,
            message_id=message_id,
            order_message_id=None,
            confirming=confirming,
            ready_ids=ready_ids,
            state=game.to_dict(),
            status=game.phase.value,
        )

    def _upsert(
        self,
        *,
        channel_id: int,
        guild_id: int,
        session_type: str,
        game_type: str,
        owner_id: int,
        thread_id: int | None,
        message_id: int | None,
        order_message_id: int | None,
        confirming: bool,
        ready_ids: set[int],
        state: dict[str, Any],
        status: str,
    ) -> None:
        now = _now()
        with self._connection() as connection:
            connection.execute(
                self._sql("""
                INSERT INTO game_sessions
                (channel_id, guild_id, session_type, game_type, owner_id, thread_id,
                 message_id, order_message_id, confirming, ready_ids, state_json,
                 status, created_at, updated_at, last_activity_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    guild_id = excluded.guild_id,
                    session_type = excluded.session_type,
                    game_type = excluded.game_type,
                    owner_id = excluded.owner_id,
                    thread_id = excluded.thread_id,
                    message_id = excluded.message_id,
                    order_message_id = excluded.order_message_id,
                    confirming = excluded.confirming,
                    ready_ids = excluded.ready_ids,
                    state_json = excluded.state_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    last_activity_at = excluded.last_activity_at
                """),
                (
                    channel_id,
                    guild_id,
                    session_type,
                    game_type,
                    owner_id,
                    thread_id,
                    message_id,
                    order_message_id,
                    confirming if self.uses_postgres else int(confirming),
                    json.dumps(sorted(ready_ids)),
                    json.dumps(state, ensure_ascii=False),
                    status,
                    now,
                    now,
                    now,
                ),
            )

    def load_all(self) -> list[StoredSession]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM game_sessions ORDER BY created_at"
            ).fetchall()
        return [
            StoredSession(
                channel_id=int(row["channel_id"]),
                guild_id=int(row["guild_id"]),
                session_type=str(row["session_type"]),
                game_type=str(row["game_type"]),
                owner_id=int(row["owner_id"]),
                thread_id=row["thread_id"],
                message_id=row["message_id"],
                order_message_id=row["order_message_id"],
                confirming=bool(row["confirming"]),
                ready_ids=tuple(int(item) for item in json.loads(row["ready_ids"])),
                state=json.loads(row["state_json"]),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                last_activity_at=str(row["last_activity_at"]),
            )
            for row in rows
        ]

    def delete(self, channel_id: int) -> None:
        with self._connection() as connection:
            connection.execute(
                self._sql("DELETE FROM game_sessions WHERE channel_id = ?"),
                (channel_id,),
            )

    def remember_closed_thread(
        self, channel_id: int, guild_id: int, owner_id: int
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                self._sql("""
                INSERT INTO closed_game_threads
                (channel_id, guild_id, owner_id, closed_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    guild_id = excluded.guild_id,
                    owner_id = excluded.owner_id,
                    closed_at = excluded.closed_at
                """),
                (channel_id, guild_id, owner_id, _now()),
            )

    def closed_thread_hosts(self) -> dict[int, int]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT channel_id, owner_id FROM closed_game_threads"
            ).fetchall()
        return {
            int(row["channel_id"]): int(row["owner_id"])
            for row in rows
        }

    def forget_closed_thread(self, channel_id: int) -> None:
        with self._connection() as connection:
            connection.execute(
                self._sql(
                    "DELETE FROM closed_game_threads WHERE channel_id = ?"
                ),
                (channel_id,),
            )

    def module_settings(
        self, guild_id: int, defaults: dict[str, bool]
    ) -> dict[str, bool]:
        settings = dict(defaults)
        with self._connection() as connection:
            rows = connection.execute(
                self._sql(
                    "SELECT module_key, enabled FROM guild_modules WHERE guild_id = ?"
                ),
                (guild_id,),
            ).fetchall()
        for row in rows:
            key = str(row["module_key"])
            if key in settings:
                settings[key] = bool(row["enabled"])
        return settings

    def is_module_enabled(
        self, guild_id: int, module_key: str, *, default: bool = True
    ) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                self._sql(
                    "SELECT enabled FROM guild_modules "
                    "WHERE guild_id = ? AND module_key = ?"
                ),
                (guild_id, module_key),
            ).fetchone()
        return default if row is None else bool(row["enabled"])

    def set_module_settings(
        self, guild_id: int, settings: dict[str, bool], *, updated_by: int
    ) -> None:
        now = _now()
        with self._connection() as connection:
            for module_key, enabled in settings.items():
                connection.execute(
                    self._sql("""
                    INSERT INTO guild_modules
                    (guild_id, module_key, enabled, updated_by, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(guild_id, module_key) DO UPDATE SET
                        enabled = excluded.enabled,
                        updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at
                    """),
                    (
                        guild_id,
                        module_key,
                        enabled if self.uses_postgres else int(enabled),
                        updated_by,
                        now,
                    ),
                )

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_admin_link(
        self, guild_id: int, user_id: int, *, ttl_minutes: int = 10
    ) -> str:
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        expires_at = (now + timedelta(minutes=ttl_minutes)).isoformat()
        with self._connection() as connection:
            connection.execute(
                self._sql("DELETE FROM admin_links WHERE expires_at <= ?"),
                (now.isoformat(),),
            )
            connection.execute(
                self._sql("""
                INSERT INTO admin_links
                (token_hash, guild_id, user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """),
                (
                    self._token_hash(token),
                    guild_id,
                    user_id,
                    now.isoformat(),
                    expires_at,
                ),
            )
        return token

    def get_admin_access(self, token: str) -> AdminAccess | None:
        token_hash = self._token_hash(token)
        with self._connection() as connection:
            row = connection.execute(
                self._sql(
                    "SELECT guild_id, user_id, expires_at FROM admin_links "
                    "WHERE token_hash = ?"
                ),
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if str(row["expires_at"]) <= _now():
                connection.execute(
                    self._sql("DELETE FROM admin_links WHERE token_hash = ?"),
                    (token_hash,),
                )
                return None
        return AdminAccess(
            guild_id=int(row["guild_id"]),
            user_id=int(row["user_id"]),
            expires_at=str(row["expires_at"]),
        )

    def consume_admin_link(self, token: str) -> None:
        with self._connection() as connection:
            connection.execute(
                self._sql("DELETE FROM admin_links WHERE token_hash = ?"),
                (self._token_hash(token),),
            )

    def set_uno_punishment(
        self,
        *,
        guild_id: int,
        channel_id: int,
        loser_id: int,
        text: str,
        position: str,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                self._sql("""
                INSERT INTO uno_punishments
                (guild_id, channel_id, loser_id, text, position, active, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, loser_id) DO UPDATE SET
                    guild_id = excluded.guild_id,
                    text = excluded.text,
                    position = excluded.position,
                    active = excluded.active,
                    updated_at = excluded.updated_at
                """),
                (
                    guild_id,
                    channel_id,
                    loser_id,
                    text,
                    position,
                    False if self.uses_postgres else 0,
                    _now(),
                ),
            )

    def activate_uno_punishments(
        self, channel_id: int, player_ids: set[int]
    ) -> list[UnoPunishment]:
        if not player_ids:
            return []
        with self._connection() as connection:
            rows = connection.execute(
                self._sql(
                    "SELECT * FROM uno_punishments WHERE channel_id = ? AND active = ?"
                ),
                (channel_id, False if self.uses_postgres else 0),
            ).fetchall()
            matched = [row for row in rows if int(row["loser_id"]) in player_ids]
            for row in matched:
                connection.execute(
                    self._sql(
                        "UPDATE uno_punishments SET active = ?, updated_at = ? "
                        "WHERE channel_id = ? AND loser_id = ?"
                    ),
                    (
                        True if self.uses_postgres else 1,
                        _now(),
                        channel_id,
                        int(row["loser_id"]),
                    ),
                )
        return [self._punishment(row, active=True) for row in matched]

    def active_uno_punishment(
        self, channel_id: int, user_id: int
    ) -> UnoPunishment | None:
        with self._connection() as connection:
            row = connection.execute(
                self._sql(
                    "SELECT * FROM uno_punishments WHERE channel_id = ? "
                    "AND loser_id = ? AND active = ?"
                ),
                (channel_id, user_id, True if self.uses_postgres else 1),
            ).fetchone()
        return None if row is None else self._punishment(row, active=True)

    def clear_active_uno_punishments(self, channel_id: int) -> None:
        with self._connection() as connection:
            connection.execute(
                self._sql(
                    "DELETE FROM uno_punishments WHERE channel_id = ? AND active = ?"
                ),
                (channel_id, True if self.uses_postgres else 1),
            )

    @staticmethod
    def _punishment(row: Any, *, active: bool) -> UnoPunishment:
        return UnoPunishment(
            guild_id=int(row["guild_id"]),
            channel_id=int(row["channel_id"]),
            loser_id=int(row["loser_id"]),
            text=str(row["text"]),
            position=str(row["position"]),
            active=active,
        )
