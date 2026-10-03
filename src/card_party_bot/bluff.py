from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import random
import re
from typing import Iterable

from .cards import Card, RANK_TEXT, cards_text, full_deck, sort_cards
from .games import GameError, Phase, Player


CLAIM_RANKS = (14, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13)
FIXED_RANKS = (14, 11, 12, 13)
CLAIM_TOKEN = re.compile(r"^(A|J|Q|K|10|[2-9])\*(\d+)$", re.IGNORECASE)


def parse_claim(text: str) -> dict[int, int]:
    """Parse declarations such as ``A*2 4*1`` into rank counts."""
    result: dict[int, int] = {}
    names = {"A": 14, "J": 11, "Q": 12, "K": 13}
    tokens = [token for token in re.split(r"[\s,，]+", text.strip()) if token]
    if not tokens:
        raise GameError("請輸入宣告，例如 `A*2 4*1`。")
    for token in tokens:
        match = CLAIM_TOKEN.fullmatch(token)
        if match is None:
            raise GameError("宣告格式錯誤，請使用 `A*2 4*1` 這種格式。")
        raw_rank, raw_count = match.groups()
        normalized_rank = raw_rank.upper()
        rank = names[normalized_rank] if normalized_rank in names else int(raw_rank)
        count = int(raw_count)
        if count < 1 or count > 4:
            raise GameError("每個宣告數量必須是 1～4。")
        result[rank] = result.get(rank, 0) + count
    if sum(result.values()) > 4:
        raise GameError("每次最多宣告並蓋下 4 張牌。")
    return result


def claim_text(claim: dict[int, int]) -> str:
    return "、".join(f"{count} 張 {RANK_TEXT[rank]}" for rank, count in claim.items())


@dataclass(slots=True)
class BluffGame:
    """The current two-mode bluff game.

    ``free`` uses the complete 54-card deck and free-form rank declarations.
    ``fixed`` uses A/J/Q/K plus two jokers and one randomly fixed claim rank.
    """

    host_id: int
    mode: str = "free"
    russian_roulette: bool = False
    text_punishment: bool = False
    failure_limit: int = 3
    rng: random.Random = field(default_factory=random.Random, repr=False)
    players: list[Player] = field(default_factory=list)
    hands: dict[int, list[Card]] = field(default_factory=dict)
    phase: Phase = Phase.LOBBY
    turn_index: int = 0
    pile: list[Card] = field(default_factory=list)
    discard_pile: list[Card] = field(default_factory=list)
    last_play_cards: list[Card] = field(default_factory=list)
    last_claim: dict[int, int] = field(default_factory=dict)
    last_claimant_id: int | None = None
    awaiting_challenge: bool = False
    pending_winner_id: int | None = None
    winner_id: int | None = None
    loser_id: int | None = None
    eliminated_ids: list[int] = field(default_factory=list)
    failure_chances: dict[int, int] = field(default_factory=dict)
    fixed_rank: int | None = None
    organized: bool = False
    responsibility_id: int | None = None
    roulette_queue: list[int] = field(default_factory=list)
    roulette_deaths: list[int] = field(default_factory=list)
    armed: bool = False
    pending_truthful: bool | None = None
    pending_double_joker: bool = False
    turn_token: int = 0
    log: list[str] = field(default_factory=list)

    min_players = 2
    max_players = 8

    def __post_init__(self) -> None:
        if self.mode not in {"free", "fixed"}:
            raise ValueError("mode must be free or fixed")
        if self.failure_limit < 1:
            raise ValueError("failure_limit must be positive")

    @property
    def kind(self) -> str:
        return f"吹牛｜{self.mode_name}"

    @property
    def mode_name(self) -> str:
        return "自由宣告" if self.mode == "free" else "指定點數"

    @property
    def current_player_id(self) -> int:
        return self.players[self.turn_index].user_id

    @property
    def active_players(self) -> list[Player]:
        return [p for p in self.players if p.user_id not in self.eliminated_ids]

    def player_name(self, user_id: int) -> str:
        return next(player.name for player in self.players if player.user_id == user_id)

    def join(self, user_id: int, name: str) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局已經開始。")
        if any(player.user_id == user_id for player in self.players):
            raise GameError("你已經在牌桌中。")
        if len(self.players) >= self.max_players:
            raise GameError("牌桌已滿。")
        self.players.append(Player(user_id, name))
        self.hands[user_id] = []

    def leave(self, user_id: int) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("開始後不能離開牌桌。")
        if user_id == self.host_id:
            raise GameError("房主不能離開，請直接關桌。")
        self.players = [player for player in self.players if player.user_id != user_id]
        self.hands.pop(user_id, None)

    def validate_start(self, user_id: int) -> None:
        if user_id != self.host_id:
            raise GameError("只有房主可以開始。")
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局已經開始。")
        if not self.min_players <= len(self.players) <= self.max_players:
            raise GameError(f"需要 {self.min_players}～{self.max_players} 人。")

    def start(self, user_id: int) -> None:
        self.validate_start(user_id)
        self.rng.shuffle(self.players)
        if self.mode == "free":
            deck = full_deck(include_jokers=True)
        else:
            deck = [Card(rank, suit) for rank in FIXED_RANKS for suit in ("C", "D", "H", "S")]
            deck.extend([Card(15, "X"), Card(16, "X")])
            self.fixed_rank = self.rng.choice(FIXED_RANKS)
        self.rng.shuffle(deck)
        self.hands = {player.user_id: [] for player in self.players}
        for index, card in enumerate(deck):
            self.hands[self.players[index % len(self.players)].user_id].append(card)
        for hand in self.hands.values():
            sort_cards(hand)
        self.phase = Phase.PLAYING
        self.turn_index = 0
        self.pile.clear()
        self.discard_pile.clear()
        self.last_play_cards.clear()
        self.last_claim.clear()
        self.last_claimant_id = None
        self.awaiting_challenge = False
        self.pending_winner_id = None
        self.winner_id = None
        self.loser_id = None
        self.eliminated_ids.clear()
        self.failure_chances = {player.user_id: self.failure_limit for player in self.players}
        self.organized = self.mode != "free"
        self.responsibility_id = None
        self.roulette_queue.clear()
        self.roulette_deaths.clear()
        self.armed = False
        self.pending_truthful = None
        self.pending_double_joker = False
        self.turn_token += 1
        self.log = [f"{self.player_name(self.current_player_id)} 先出。"]
        if self.mode == "fixed" and self.fixed_rank is not None:
            self.log.append(f"本局固定宣告 {RANK_TEXT[self.fixed_rank]}。")

    def hand(self, user_id: int) -> list[Card]:
        if user_id not in self.hands:
            raise GameError("你不在這桌。")
        return list(self.hands[user_id])

    def organize(self, user_id: int) -> list[list[Card]]:
        if self.mode != "free":
            raise GameError("指定點數模式不需要整理牌。")
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if user_id not in self.hands:
            raise GameError("你不在這桌。")
        if self.organized:
            raise GameError("本局已經整理過牌。")
        groups: list[list[Card]] = []
        for player in self.players:
            groups.extend(self._discard_four_of_a_kind(player.user_id))
        self.organized = True
        if groups:
            shown = "；".join(cards_text(group) for group in groups)
            self.log.append(f"開局整理棄牌：{shown}")
        else:
            self.log.append("開局整理完成，沒有四張同點數。")
        return groups

    def play(
        self,
        user_id: int,
        card_codes: Iterable[str],
        declaration: str | None = None,
    ) -> str:
        self._require_turn(user_id)
        if self.mode == "free" and not self.organized:
            raise GameError("請先按「整理牌」完成開局整理。")
        if self.awaiting_challenge:
            raise GameError("請先決定是否質疑上一手。")
        if self.roulette_queue:
            raise GameError("請先完成俄羅斯輪盤。")
        codes = list(card_codes)
        if not 1 <= len(codes) <= 4:
            raise GameError("每次必須蓋 1～4 張牌。")
        if len(set(codes)) != len(codes):
            raise GameError("同一張牌不能重複選擇。")
        by_code = {card.code: card for card in self.hands[user_id]}
        try:
            selected = [by_code[code] for code in codes]
        except KeyError as error:
            raise GameError("選到不存在於手牌中的牌。") from error
        if self.mode == "free":
            claim = parse_claim(declaration or "")
        else:
            assert self.fixed_rank is not None
            claim = {self.fixed_rank: len(selected)}
        if sum(claim.values()) != len(selected):
            raise GameError("宣告總張數必須等於實際蓋下的張數。")
        self._close_previous_window()
        for card in selected:
            self.hands[user_id].remove(card)
        self.pile.extend(selected)
        self.last_play_cards = selected
        self.last_claim = claim
        self.last_claimant_id = user_id
        self.awaiting_challenge = True
        self.pending_winner_id = user_id if not self.hands[user_id] else None
        self.log.append(f"{self.player_name(user_id)} 宣告 {claim_text(claim)}。")
        self._advance_turn()
        self.turn_token += 1
        return self.log[-1]

    def accept(self, user_id: int) -> str:
        self._require_challenge_window(user_id)
        claimant = self.last_claimant_id
        self.awaiting_challenge = False
        self.last_play_cards = []
        self.last_claim = {}
        self.last_claimant_id = None
        if self.pending_winner_id is not None:
            self._finish(self.pending_winner_id)
            return f"{self.player_name(self.winner_id)} 的最後一手被接受，獲勝！"
        self.pending_winner_id = None
        assert claimant is not None
        self.log.append(f"{self.player_name(user_id)} 接受上一手，繼續出牌。")
        self.turn_token += 1
        return self.log[-1]

    def challenge(self, user_id: int) -> tuple[bool, list[Card], int | None, bool]:
        self._require_challenge_window(user_id)
        assert self.last_claimant_id is not None
        claimant_id = self.last_claimant_id
        revealed = list(self.last_play_cards)
        truthful = self._truthful(revealed, self.last_claim)
        double_joker = truthful and {15, 16}.issubset({card.rank for card in revealed})
        responsibility_id = claimant_id if not truthful else user_id
        collector_id = responsibility_id
        self.hands[collector_id].extend(self.pile)
        sort_cards(self.hands[collector_id])
        self.pile.clear()
        discarded = self._discard_four_of_a_kind(collector_id) if self.mode == "free" else []
        if discarded:
            self.log.append(
                "自動棄牌：" + "；".join(cards_text(group) for group in discarded)
            )
        self.awaiting_challenge = False
        self.pending_truthful = truthful
        self.pending_double_joker = double_joker
        self.roulette_deaths.clear()
        self.last_play_cards = []
        self.last_claim = {}
        self.last_claimant_id = None

        if double_joker:
            self.log.append("雙鬼被質疑且宣告成立，觸發雙鬼事件！")
            if self.russian_roulette:
                self.roulette_queue = [
                    player.user_id
                    for player in self.active_players
                    if player.user_id != claimant_id
                ]
                self.responsibility_id = self.roulette_queue[0] if self.roulette_queue else None
            else:
                victim = self.rng.choice([player.user_id for player in self.active_players])
                self._eliminate(victim)
                self._finish_after_resolution(claimant_id, truthful)
                responsibility_id = victim
        elif self.russian_roulette:
            self.roulette_queue = [responsibility_id]
            self.responsibility_id = responsibility_id
        else:
            self.failure_chances[responsibility_id] -= 1
            remaining = self.failure_chances[responsibility_id]
            self.log.append(
                f"{self.player_name(responsibility_id)} 扣 1 次失敗額度，剩 {remaining} 次。"
            )
            if remaining <= 0:
                self._eliminate(responsibility_id)
            self._finish_after_resolution(claimant_id, truthful)
        self.armed = False
        self.turn_token += 1
        return truthful, revealed, responsibility_id, double_joker

    def arm(self, user_id: int) -> str:
        if not self.roulette_queue or user_id != self.roulette_queue[0]:
            raise GameError("現在不是你上膛。")
        if self.armed:
            raise GameError("你已經上膛，請扣下扳機。")
        self.armed = True
        self.log.append(f"{self.player_name(user_id)} 已上膛。")
        return self.log[-1]

    def pull_trigger(self, user_id: int) -> bool:
        if not self.roulette_queue or user_id != self.roulette_queue[0]:
            raise GameError("現在不是你扣下扳機。")
        if not self.armed:
            raise GameError("必須先上膛。")
        died = self.rng.randrange(6) == 0
        if died:
            if self.pending_double_joker:
                self._eliminate(user_id, record_loser=False)
                self.roulette_deaths.append(user_id)
            else:
                self._eliminate(user_id)
            self.log.append(f"{self.player_name(user_id)} 中槍，淘汰。")
        else:
            self.log.append(f"{self.player_name(user_id)} 扣下扳機，平安存活。")
        self.roulette_queue.pop(0)
        self.armed = False
        self.responsibility_id = self.roulette_queue[0] if self.roulette_queue else None
        if not self.roulette_queue:
            if self.loser_id is None and self.roulette_deaths:
                self.loser_id = self.rng.choice(self.roulette_deaths)
            claimant_id = self.pending_winner_id
            truthful = bool(self.pending_truthful)
            self._finish_after_resolution(claimant_id, truthful)
        self.turn_token += 1
        return died

    def _truthful(self, cards: list[Card], claim: dict[int, int]) -> bool:
        available = Counter(card.rank for card in cards if card.rank not in {15, 16})
        jokers = sum(card.rank in {15, 16} for card in cards)
        if any(rank not in claim for rank in available):
            return False
        deficit = 0
        for rank, needed in claim.items():
            actual = available.get(rank, 0)
            if actual > needed:
                return False
            deficit += needed - actual
        return deficit == jokers and sum(claim.values()) == len(cards)

    def _discard_four_of_a_kind(self, user_id: int) -> list[list[Card]]:
        hand = self.hands[user_id]
        groups: list[list[Card]] = []
        for rank in CLAIM_RANKS:
            group = [card for card in hand if card.rank == rank and card.suit != "X"]
            if len(group) == 4:
                for card in group:
                    hand.remove(card)
                self.discard_pile.extend(group)
                groups.append(group)
        sort_cards(hand)
        return groups

    def _eliminate(self, user_id: int, *, record_loser: bool = True) -> None:
        if user_id in self.eliminated_ids:
            return
        self.eliminated_ids.append(user_id)
        if record_loser and self.loser_id is None:
            self.loser_id = user_id
        self.discard_pile.extend(self.hands[user_id])
        self.hands[user_id] = []
        if user_id == self.current_player_id and len(self.active_players) > 1:
            self._advance_turn()

    def _finish_after_resolution(self, claimant_id: int | None, truthful: bool) -> None:
        if claimant_id is not None and truthful and self.pending_winner_id == claimant_id:
            if claimant_id not in self.eliminated_ids and not self.hands[claimant_id]:
                self._finish(claimant_id)
                return
        self.pending_winner_id = None
        if len(self.active_players) <= 1:
            winner = self.active_players[0].user_id if self.active_players else None
            if winner is not None:
                self._finish(winner)

    def _finish(self, winner_id: int) -> None:
        self.winner_id = winner_id
        self.phase = Phase.FINISHED
        self.awaiting_challenge = False
        self.roulette_queue.clear()
        self.responsibility_id = None
        self.armed = False
        self.log.append(f"{self.player_name(winner_id)} 獲勝！")

    def _require_turn(self, user_id: int) -> None:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if user_id in self.eliminated_ids:
            raise GameError("你已被淘汰。")
        if user_id != self.current_player_id:
            raise GameError(f"還沒輪到你，現在是 {self.player_name(self.current_player_id)}。")

    def _require_challenge_window(self, user_id: int) -> None:
        self._require_turn(user_id)
        if not self.awaiting_challenge:
            raise GameError("目前沒有可以質疑的上一手。")

    def _close_previous_window(self) -> None:
        if self.awaiting_challenge:
            raise GameError("請先接受或質疑上一手。")

    def _advance_turn(self) -> None:
        if not self.players:
            return
        for offset in range(1, len(self.players) + 1):
            candidate = (self.turn_index + offset) % len(self.players)
            if self.players[candidate].user_id not in self.eliminated_ids:
                self.turn_index = candidate
                return
