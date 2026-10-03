from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
import random

from .games import GameError, Player


class WerewolfPhase(str, Enum):
    LOBBY = "lobby"
    NIGHT_ACTIONS = "night_actions"
    RESOLUTION = "resolution"
    DAY_REVEAL = "day_reveal"
    LAST_WORDS = "last_words"
    DAY_DISCUSSION = "day_discussion"
    VOTING = "voting"
    GAME_OVER = "game_over"


class Role(str, Enum):
    VILLAGER = "villager"
    WEREWOLF = "werewolf"
    SEER = "seer"
    WITCH = "witch"
    HUNTER = "hunter"


ROLE_NAMES = {
    Role.VILLAGER: "村民",
    Role.WEREWOLF: "狼人",
    Role.SEER: "預言家",
    Role.WITCH: "女巫",
    Role.HUNTER: "獵人",
}


def role_template(player_count: int, forest_mode: bool) -> list[Role]:
    """Return the project's documented small-table template.

    Common multi-night tables typically use two wolves for 6–8 players and
    three around 9–11. The project-specific exception is five players: two
    wolves and no Seer. Forest mode always adds Witch and Hunter together.
    """
    if not 5 <= player_count <= 12:
        raise GameError("狼人殺目前支援 5～12 人。")
    wolf_count = 2 if player_count <= 8 else 3 if player_count <= 11 else 4
    roles: list[Role] = [Role.WEREWOLF] * wolf_count
    if player_count >= 6:
        roles.append(Role.SEER)
    if forest_mode:
        roles.extend([Role.WITCH, Role.HUNTER])
    if len(roles) > player_count:
        raise GameError("這個人數無法容納所選角色配套。")
    roles.extend([Role.VILLAGER] * (player_count - len(roles)))
    return roles


@dataclass(slots=True)
class WerewolfRules:
    forest_mode: bool = False
    wolf_tie: str = "revote"
    seer_mode: str = "identity"
    last_words: bool = True

    def __post_init__(self) -> None:
        if self.wolf_tie not in {"revote", "random", "no_kill"}:
            raise ValueError("invalid wolf tie rule")
        if self.seer_mode not in {"identity", "camp"}:
            raise ValueError("invalid seer mode")


@dataclass(slots=True)
class WerewolfGame:
    host_id: int
    rules: WerewolfRules = field(default_factory=WerewolfRules)
    rng: random.Random = field(default_factory=random.Random, repr=False)
    players: list[Player] = field(default_factory=list)
    roles: dict[int, Role] = field(default_factory=dict)
    alive_ids: set[int] = field(default_factory=set)
    phase: WerewolfPhase = WerewolfPhase.LOBBY
    day_number: int = 0
    wolf_votes: dict[int, int] = field(default_factory=dict)
    wolf_revote_targets: set[int] | None = None
    wolf_target_id: int | None = None
    seer_target_id: int | None = None
    seer_history: list[tuple[int, int, str]] = field(default_factory=list)
    witch_action: str | None = None
    witch_target_id: int | None = None
    witch_antidote_used: bool = False
    witch_poison_used: bool = False
    pending_deaths: list[int] = field(default_factory=list)
    public_deaths: list[int] = field(default_factory=list)
    hunter_queue: list[int] = field(default_factory=list)
    hunter_triggered: set[int] = field(default_factory=set)
    last_words_pending: list[int] = field(default_factory=list)
    last_words_used: set[int] = field(default_factory=set)
    day_votes: dict[int, int] = field(default_factory=dict)
    winner: str | None = None
    log: list[str] = field(default_factory=list)

    min_players = 5
    max_players = 12

    def join(self, user_id: int, name: str) -> None:
        if self.phase is not WerewolfPhase.LOBBY:
            raise GameError("遊戲已經開始。")
        if any(player.user_id == user_id for player in self.players):
            raise GameError("你已經加入。")
        if len(self.players) >= self.max_players:
            raise GameError("遊戲已滿。")
        self.players.append(Player(user_id, name))

    def leave(self, user_id: int) -> None:
        if self.phase is not WerewolfPhase.LOBBY:
            raise GameError("遊戲開始後不能離開。")
        if user_id == self.host_id:
            raise GameError("房主不能離開，請取消整局。")
        before = len(self.players)
        self.players = [player for player in self.players if player.user_id != user_id]
        if len(self.players) == before:
            raise GameError("你不在這局。")

    def validate_start(self, user_id: int) -> None:
        if user_id != self.host_id:
            raise GameError("只有房主可以開始。")
        if self.phase is not WerewolfPhase.LOBBY:
            raise GameError("遊戲已經開始。")
        role_template(len(self.players), self.rules.forest_mode)

    def start(self, user_id: int) -> None:
        self.validate_start(user_id)
        self.rng.shuffle(self.players)
        roles = role_template(len(self.players), self.rules.forest_mode)
        self.rng.shuffle(roles)
        self.roles = {
            player.user_id: role for player, role in zip(self.players, roles, strict=True)
        }
        self.alive_ids = {player.user_id for player in self.players}
        self.day_number = 0
        self.log = ["角色已分配，第一個夜晚開始。"]
        self.begin_night()

    @property
    def alive_players(self) -> list[Player]:
        return [player for player in self.players if player.user_id in self.alive_ids]

    def role_of(self, user_id: int) -> Role:
        try:
            return self.roles[user_id]
        except KeyError as error:
            raise GameError("你不在這局。") from error

    def player_name(self, user_id: int) -> str:
        return next(player.name for player in self.players if player.user_id == user_id)

    def begin_night(self) -> None:
        if self.winner is not None:
            raise GameError("遊戲已經結束。")
        self.day_number += 1
        self.phase = WerewolfPhase.NIGHT_ACTIONS
        self.wolf_votes.clear()
        self.wolf_revote_targets = None
        self.wolf_target_id = None
        self.seer_target_id = None
        self.witch_action = None
        self.witch_target_id = None
        self.pending_deaths.clear()
        self.day_votes.clear()
        self.log.append(f"第 {self.day_number} 夜開始。")

    def legal_wolf_targets(self) -> list[int]:
        targets = [
            user_id
            for user_id in self.alive_ids
            if self.roles[user_id] is not Role.WEREWOLF
        ]
        if self.wolf_revote_targets is not None:
            targets = [target for target in targets if target in self.wolf_revote_targets]
        return targets

    def wolf_vote(self, user_id: int, target_id: int) -> int | None:
        self._require_phase(WerewolfPhase.NIGHT_ACTIONS)
        self._require_alive_role(user_id, Role.WEREWOLF)
        if target_id not in self.legal_wolf_targets():
            raise GameError("狼人只能選擇仍存活的非狼人。")
        self.wolf_votes[user_id] = target_id
        living_wolves = [
            wolf_id
            for wolf_id in self.alive_ids
            if self.roles[wolf_id] is Role.WEREWOLF
        ]
        if not all(wolf_id in self.wolf_votes for wolf_id in living_wolves):
            return None
        counts = Counter(self.wolf_votes.values())
        top = max(counts.values())
        tied = [target for target, votes in counts.items() if votes == top]
        if len(tied) == 1:
            self.wolf_target_id = tied[0]
            self.wolf_revote_targets = None
            return self.wolf_target_id
        if self.rules.wolf_tie == "random":
            self.wolf_target_id = self.rng.choice(tied)
            self.wolf_revote_targets = None
            return self.wolf_target_id
        if self.rules.wolf_tie == "no_kill":
            self.wolf_target_id = None
            self.wolf_revote_targets = set()
            return None
        self.wolf_votes.clear()
        self.wolf_revote_targets = set(tied)
        return None

    @property
    def wolf_vote_complete(self) -> bool:
        if self.wolf_revote_targets == set():
            return True
        return self.wolf_target_id is not None

    def seer_check(self, user_id: int, target_id: int) -> str:
        self._require_phase(WerewolfPhase.NIGHT_ACTIONS)
        self._require_alive_role(user_id, Role.SEER)
        if self.seer_target_id is not None:
            raise GameError("你今晚已經查驗過。")
        if target_id == user_id or target_id not in self.alive_ids:
            raise GameError("請選擇另一位存活玩家。")
        self.seer_target_id = target_id
        role = self.roles[target_id]
        result = ROLE_NAMES[role] if self.rules.seer_mode == "identity" else (
            "平民" if role is Role.VILLAGER else "非平民"
        )
        self.seer_history.append((self.day_number, target_id, result))
        return result

    def witch_choose(self, user_id: int, action: str, target_id: int | None = None) -> None:
        self._require_phase(WerewolfPhase.NIGHT_ACTIONS)
        self._require_alive_role(user_id, Role.WITCH)
        if self.witch_action is not None:
            raise GameError("女巫今晚已經做出選擇。")
        if action not in {"save", "poison", "pass"}:
            raise GameError("未知的女巫行動。")
        if action == "save":
            if self.witch_antidote_used:
                raise GameError("解藥已經用過。")
            if not self.wolf_vote_complete or self.wolf_target_id is None:
                raise GameError("狼人尚未決定有效擊殺目標。")
            if self.wolf_target_id == user_id and self.day_number != 1:
                raise GameError("女巫只有首夜可以自救。")
            target_id = self.wolf_target_id
        elif action == "poison":
            if self.witch_poison_used:
                raise GameError("毒藥已經用過。")
            if target_id is None or target_id not in self.alive_ids:
                raise GameError("請選擇一位存活玩家。")
        else:
            target_id = None
        self.witch_action = action
        self.witch_target_id = target_id

    def night_ready(self) -> bool:
        self._require_phase(WerewolfPhase.NIGHT_ACTIONS)
        if not self.wolf_vote_complete:
            return False
        living_roles = {self.roles[user_id] for user_id in self.alive_ids}
        if Role.SEER in living_roles and self.seer_target_id is None:
            return False
        if Role.WITCH in living_roles and self.witch_action is None:
            return False
        return True

    def resolve_night(self) -> list[int]:
        if not self.night_ready():
            raise GameError("仍有夜間角色尚未完成行動。")
        self.phase = WerewolfPhase.RESOLUTION
        deaths: list[int] = []
        if self.wolf_target_id is not None and self.witch_action != "save":
            deaths.append(self.wolf_target_id)
        if self.witch_action == "save":
            self.witch_antidote_used = True
        elif self.witch_action == "poison" and self.witch_target_id is not None:
            self.witch_poison_used = True
            if self.witch_target_id not in deaths:
                deaths.append(self.witch_target_id)
        self.pending_deaths = deaths
        self.phase = WerewolfPhase.DAY_REVEAL
        return list(deaths)

    def reveal_deaths(self) -> list[int]:
        self._require_phase(WerewolfPhase.DAY_REVEAL)
        deaths = list(self.pending_deaths)
        for user_id in deaths:
            self._kill(user_id)
        self.pending_deaths.clear()
        self.public_deaths = deaths
        self.last_words_pending = list(deaths) if self.rules.last_words else []
        self._queue_hunters(deaths)
        if not self.hunter_queue:
            self._check_win()
        if self.winner is None:
            self.phase = (
                WerewolfPhase.LAST_WORDS
                if self.last_words_pending
                else WerewolfPhase.DAY_DISCUSSION
            )
        return deaths

    def submit_last_words(self, user_id: int) -> None:
        self._require_phase(WerewolfPhase.LAST_WORDS)
        if user_id not in self.last_words_pending:
            raise GameError("你目前沒有遺言機會。")
        self.last_words_pending.remove(user_id)
        self.last_words_used.add(user_id)
        if not self.last_words_pending:
            self.phase = WerewolfPhase.DAY_DISCUSSION

    def begin_vote(self, user_id: int) -> None:
        if user_id != self.host_id:
            raise GameError("只有房主可以開始放逐投票。")
        self._require_phase(WerewolfPhase.DAY_DISCUSSION)
        self.day_votes.clear()
        self.phase = WerewolfPhase.VOTING

    def day_vote(self, user_id: int, target_id: int) -> int | None:
        self._require_phase(WerewolfPhase.VOTING)
        if user_id not in self.alive_ids:
            raise GameError("只有存活玩家可以投票。")
        if target_id not in self.alive_ids:
            raise GameError("只能投給存活玩家。")
        self.day_votes[user_id] = target_id
        if len(self.day_votes) < len(self.alive_ids):
            return None
        return self.resolve_day_vote()

    def resolve_day_vote(self) -> int | None:
        self._require_phase(WerewolfPhase.VOTING)
        if len(self.day_votes) < len(self.alive_ids):
            raise GameError("還有人尚未投票。")
        counts = Counter(self.day_votes.values())
        top = max(counts.values())
        tied = [target for target, votes in counts.items() if votes == top]
        exiled = tied[0] if len(tied) == 1 else None
        deaths = [exiled] if exiled is not None else []
        if exiled is not None:
            self._kill(exiled)
            self._queue_hunters(deaths)
            self.last_words_pending = [exiled] if self.rules.last_words else []
        self.public_deaths = deaths
        if not self.hunter_queue:
            self._check_win()
        if self.winner is None:
            self.phase = (
                WerewolfPhase.LAST_WORDS
                if self.last_words_pending
                else WerewolfPhase.DAY_DISCUSSION
            )
        return exiled

    def hunter_shoot(self, hunter_id: int, target_id: int) -> None:
        if not self.hunter_queue or self.hunter_queue[0] != hunter_id:
            raise GameError("現在沒有輪到你開槍。")
        if target_id not in self.alive_ids:
            raise GameError("獵人只能帶走仍存活的玩家。")
        self.hunter_queue.pop(0)
        self.hunter_triggered.add(hunter_id)
        self._kill(target_id)
        self._queue_hunters([target_id])
        if not self.hunter_queue:
            self._check_win()

    def _queue_hunters(self, deaths: list[int]) -> None:
        for user_id in deaths:
            if (
                self.roles.get(user_id) is Role.HUNTER
                and user_id not in self.hunter_triggered
                and user_id not in self.hunter_queue
            ):
                self.hunter_queue.append(user_id)

    def _kill(self, user_id: int) -> None:
        self.alive_ids.discard(user_id)

    def _check_win(self) -> str | None:
        alive_wolves = [uid for uid in self.alive_ids if self.roles[uid] is Role.WEREWOLF]
        alive_nonwolves = [uid for uid in self.alive_ids if self.roles[uid] is not Role.WEREWOLF]
        if not alive_wolves:
            self.winner = "villagers"
        elif not alive_nonwolves:
            self.winner = "werewolves"
        if self.winner is not None:
            self.phase = WerewolfPhase.GAME_OVER
        return self.winner

    def _require_phase(self, phase: WerewolfPhase) -> None:
        if self.phase is not phase:
            raise GameError(f"目前階段不能執行這個操作（{self.phase.value}）。")

    def _require_alive_role(self, user_id: int, role: Role) -> None:
        if user_id not in self.alive_ids or self.roles.get(user_id) is not role:
            raise GameError("你沒有這個存活角色的操作權限。")
