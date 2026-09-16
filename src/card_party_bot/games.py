from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable

from .cards import Card, RANK_POWER, SUIT_POWER, cards_text, full_deck, sort_cards


class GameError(ValueError):
    """A rule violation safe to display to a Discord user."""


class Phase(str, Enum):
    LOBBY = "lobby"
    PLAYING = "playing"
    FINISHED = "finished"


@dataclass(slots=True)
class Player:
    user_id: int
    name: str


@dataclass(frozen=True, slots=True)
class Combination:
    size: int
    category: int
    category_name: str
    key: tuple[int, ...]

    def beats(self, other: "Combination") -> bool:
        if self.size != other.size:
            return False
        if self.size == 5 and self.category != other.category:
            return self.category > other.category
        if self.category != other.category:
            return False
        return self.key > other.key


def classify_big_two(cards: Iterable[Card]) -> Combination:
    picked = list(cards)
    if len(set(picked)) != len(picked):
        raise GameError("不能重複選同一張牌。")

    count = len(picked)
    ranks = Counter(card.rank for card in picked)
    powers = sorted((RANK_POWER[card.rank] for card in picked), reverse=True)

    jokers = [card for card in picked if card.suit == "X"]
    if jokers:
        if count == 1:
            card = picked[0]
            return Combination(1, 0, "單張", (RANK_POWER[card.rank], 0))
        if count == 2 and len(jokers) == 2:
            return Combination(2, 0, "一對鬼牌", (RANK_POWER[16], 0))
        raise GameError("鬼牌目前只能單張出，或兩張鬼牌一起當一對出。")

    if count == 1:
        card = picked[0]
        return Combination(1, 0, "單張", (RANK_POWER[card.rank], SUIT_POWER[card.suit]))

    if count == 2 and len(ranks) == 1:
        rank = picked[0].rank
        return Combination(2, 0, "一對", (RANK_POWER[rank], max(SUIT_POWER[c.suit] for c in picked)))

    if count == 3 and len(ranks) == 1:
        return Combination(3, 0, "三條", (RANK_POWER[picked[0].rank],))

    if count != 5:
        raise GameError("只能出單張、對子、三條或五張牌型。")

    groups = sorted(ranks.values())
    is_flush = len({card.suit for card in picked}) == 1
    unique_powers = sorted({RANK_POWER[card.rank] for card in picked})
    is_straight = len(unique_powers) == 5 and unique_powers[-1] - unique_powers[0] == 4
    high_suit = max(
        SUIT_POWER[card.suit]
        for card in picked
        if RANK_POWER[card.rank] == max(powers)
    )

    if is_straight and is_flush:
        return Combination(5, 4, "同花順", (max(powers), high_suit))
    if groups == [1, 4]:
        four_rank = next(rank for rank, amount in ranks.items() if amount == 4)
        return Combination(5, 3, "鐵支", (RANK_POWER[four_rank],))
    if groups == [2, 3]:
        triple_rank = next(rank for rank, amount in ranks.items() if amount == 3)
        return Combination(5, 2, "葫蘆", (RANK_POWER[triple_rank],))
    if is_flush:
        ordered = tuple(sorted((RANK_POWER[c.rank] for c in picked), reverse=True))
        return Combination(5, 1, "同花", ordered + (SUIT_POWER[picked[0].suit],))
    if is_straight:
        return Combination(5, 0, "順子", (max(powers), high_suit))

    raise GameError("這五張牌不是有效牌型。")


@dataclass(slots=True)
class BigTwoGame:
    host_id: int
    include_jokers: bool = False
    rng: random.Random = field(default_factory=random.Random)
    players: list[Player] = field(default_factory=list)
    hands: dict[int, list[Card]] = field(default_factory=dict)
    phase: Phase = Phase.LOBBY
    turn_index: int = 0
    current_cards: list[Card] = field(default_factory=list)
    current_combo: Combination | None = None
    last_player_id: int | None = None
    pass_count: int = 0
    first_play: bool = True
    winner_id: int | None = None
    log: list[str] = field(default_factory=list)

    kind: str = "大老二"
    min_players: int = 3
    max_players: int = 4

    def join(self, user_id: int, name: str) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局已經開始。")
        if any(player.user_id == user_id for player in self.players):
            raise GameError("你已經在牌桌內。")
        if len(self.players) >= self.max_players:
            raise GameError("這桌已經滿了。")
        self.players.append(Player(user_id, name))

    def leave(self, user_id: int) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局開始後不能離桌。")
        if not any(player.user_id == user_id for player in self.players):
            raise GameError("你不在這桌。")
        self.players = [player for player in self.players if player.user_id != user_id]
        if self.host_id == user_id and self.players:
            self.host_id = self.players[0].user_id

    def start(self, user_id: int) -> None:
        self.validate_start(user_id)

        # The seat order is freshly shuffled every game. After dealing, rotate it
        # so the holder of ♣3 is shown first and play proceeds in that order.
        self.rng.shuffle(self.players)
        deck = full_deck(include_jokers=self.include_jokers)
        self.rng.shuffle(deck)
        self.hands = {player.user_id: [] for player in self.players}

        player_count = len(self.players)
        base_cards = len(deck) // player_count
        dealt_count = base_cards * player_count
        for index, card in enumerate(deck[:dealt_count]):
            self.hands[self.players[index % player_count].user_id].append(card)

        # Extra cards are assigned using the hands as they were immediately after
        # the even deal: first to the ♣3 holder, then to the remaining players in
        # ascending order of their original lowest card.
        club_three = Card(3, "C")
        starter_id = next(uid for uid, hand in self.hands.items() if club_three in hand)
        minimum_order = sorted(
            self.players,
            key=lambda player: min(card.sort_key for card in self.hands[player.user_id]),
        )
        extra_recipients = [starter_id] + [
            player.user_id for player in minimum_order if player.user_id != starter_id
        ]
        extra_log: list[str] = []
        for card, recipient_id in zip(deck[dealt_count:], extra_recipients, strict=False):
            self.hands[recipient_id].append(card)
            extra_log.append(f"餘牌 {card.label} 分給 {self.player_name(recipient_id)}。")

        for hand in self.hands.values():
            sort_cards(hand)

        starter_index = self._index_of(starter_id)
        self.players = self.players[starter_index:] + self.players[:starter_index]
        self.turn_index = 0
        self.current_cards = []
        self.current_combo = None
        self.last_player_id = None
        self.pass_count = 0
        self.first_play = True
        self.winner_id = None
        self.phase = Phase.PLAYING
        self.log = [f"{self.player_name(starter_id)} 持有 ♣3，先出牌。", *extra_log]

    def validate_start(self, user_id: int) -> None:
        if user_id != self.host_id:
            raise GameError("只有房主可以開始。")
        if self.phase is Phase.PLAYING:
            raise GameError("牌局正在進行。")
        if not self.min_players <= len(self.players) <= self.max_players:
            raise GameError("大老二需要 3～4 位玩家。")

    @property
    def current_player_id(self) -> int:
        return self.players[self.turn_index].user_id

    def hand(self, user_id: int) -> list[Card]:
        if user_id not in self.hands:
            raise GameError("你不在這桌。")
        return self.hands[user_id]

    def play(self, user_id: int, card_codes: Iterable[str]) -> str:
        self._require_turn(user_id)
        codes = list(card_codes)
        hand_by_code = {card.code: card for card in self.hand(user_id)}
        if not codes or any(code not in hand_by_code for code in codes):
            raise GameError("選取的牌已失效，請重新打開手牌。")
        cards = [hand_by_code[code] for code in codes]
        combo = classify_big_two(cards)

        if self.first_play and Card(3, "C") not in cards:
            raise GameError("第一手必須包含 ♣3。")
        if self.current_combo is not None:
            if combo.size != self.current_combo.size:
                raise GameError(f"這一輪必須出 {self.current_combo.size} 張牌。")
            if not combo.beats(self.current_combo):
                raise GameError("這組牌沒有大過桌面上的牌。")

        for card in cards:
            self.hands[user_id].remove(card)
        self.current_cards = sorted(cards, key=lambda card: card.sort_key)
        self.current_combo = combo
        self.last_player_id = user_id
        self.pass_count = 0
        self.first_play = False
        message = f"{self.player_name(user_id)} 出了 {combo.category_name}（{cards_text(cards)}）。"
        self.log.append(message)

        if not self.hands[user_id]:
            self.winner_id = user_id
            self.phase = Phase.FINISHED
            self.log.append(f"🎉 {self.player_name(user_id)} 出完手牌，獲勝！")
        else:
            self.turn_index = (self.turn_index + 1) % len(self.players)
        return message

    def pass_turn(self, user_id: int) -> str:
        self._require_turn(user_id)
        if self.current_combo is None:
            raise GameError("你是本輪首家，不能跳過。")
        self.pass_count += 1
        message = f"{self.player_name(user_id)} Pass。"
        self.log.append(message)
        if self.pass_count >= len(self.players) - 1:
            assert self.last_player_id is not None
            self.turn_index = self._index_of(self.last_player_id)
            self.current_cards = []
            self.current_combo = None
            self.pass_count = 0
            self.log.append(f"新一輪由 {self.player_name(self.last_player_id)} 出牌。")
        else:
            self.turn_index = (self.turn_index + 1) % len(self.players)
        return message

    def _require_turn(self, user_id: int) -> None:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if user_id != self.current_player_id:
            raise GameError(f"還沒輪到你，現在是 {self.player_name(self.current_player_id)}。")

    def _index_of(self, user_id: int) -> int:
        return next(index for index, player in enumerate(self.players) if player.user_id == user_id)

    def player_name(self, user_id: int) -> str:
        return next(player.name for player in self.players if player.user_id == user_id)


@dataclass(slots=True)
class OldMaidGame:
    host_id: int
    rng: random.Random = field(default_factory=random.Random)
    players: list[Player] = field(default_factory=list)
    hands: dict[int, list[Card]] = field(default_factory=dict)
    phase: Phase = Phase.LOBBY
    turn_index: int = 0
    turn_token: int = 0
    loser_id: int | None = None
    discarded_pairs: int = 0
    log: list[str] = field(default_factory=list)

    kind: str = "抽鬼牌"
    min_players: int = 2
    max_players: int = 8

    def join(self, user_id: int, name: str) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局已經開始。")
        if any(player.user_id == user_id for player in self.players):
            raise GameError("你已經在牌桌內。")
        if len(self.players) >= self.max_players:
            raise GameError("這桌已經滿了。")
        self.players.append(Player(user_id, name))

    def leave(self, user_id: int) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局開始後不能離桌。")
        if not any(player.user_id == user_id for player in self.players):
            raise GameError("你不在這桌。")
        self.players = [player for player in self.players if player.user_id != user_id]
        if self.host_id == user_id and self.players:
            self.host_id = self.players[0].user_id

    def start(self, user_id: int) -> None:
        self.validate_start(user_id)
        self.rng.shuffle(self.players)

        # Old Maid uses a complete 52-card deck plus one actual joker. Every
        # ordinary rank can therefore be fully paired; the joker is the sole
        # unmatched card left at the end.
        deck = [*full_deck(), Card(17, "X")]
        self.rng.shuffle(deck)
        self.hands = {player.user_id: [] for player in self.players}
        for index, card in enumerate(deck):
            self.hands[self.players[index % len(self.players)].user_id].append(card)

        self.discarded_pairs = 0
        for user_id in self.hands:
            self.discarded_pairs += self._discard_all_pairs(user_id)
            self.rng.shuffle(self.hands[user_id])

        self.turn_index = self._next_index(-1)
        self.turn_token += 1
        self.loser_id = None
        self.log = ["已隨機排定玩家順序並丟棄所有成對的牌，開始抽牌。"]
        remaining = [player.user_id for player in self.players if self.hands[player.user_id]]
        if len(remaining) <= 1:
            self.phase = Phase.FINISHED
            self.loser_id = remaining[0] if remaining else None
            if self.loser_id is not None:
                self.log.append(f"👻 {self.player_name(self.loser_id)} 拿著鬼牌，輸了這局。")
        else:
            self.phase = Phase.PLAYING

    def validate_start(self, user_id: int) -> None:
        if user_id != self.host_id:
            raise GameError("只有房主可以開始。")
        if self.phase is Phase.PLAYING:
            raise GameError("牌局正在進行。")
        if not self.min_players <= len(self.players) <= self.max_players:
            raise GameError("抽鬼牌需要 2～8 位玩家。")

    @property
    def current_player_id(self) -> int:
        return self.players[self.turn_index].user_id

    @property
    def target_player_id(self) -> int:
        return self.players[self._next_index(self.turn_index)].user_id

    def hand(self, user_id: int) -> list[Card]:
        if user_id not in self.hands:
            raise GameError("你不在這桌。")
        return self.hands[user_id]

    def draw(self, user_id: int, target_id: int, card_index: int, turn_token: int) -> tuple[Card, bool]:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if user_id != self.current_player_id:
            raise GameError(f"還沒輪到你，現在是 {self.player_name(self.current_player_id)}。")
        if turn_token != self.turn_token or target_id != self.target_player_id:
            raise GameError("抽牌選單已失效，請重新按「抽一張」。")
        target_hand = self.hands[target_id]
        if not 0 <= card_index < len(target_hand):
            raise GameError("那張牌已經不存在，請重新抽牌。")

        card = target_hand.pop(card_index)
        own_hand = self.hands[user_id]
        matching = next((held for held in own_hand if held.rank == card.rank), None)
        made_pair = matching is not None
        if matching is not None:
            own_hand.remove(matching)
            self.discarded_pairs += 1
        else:
            own_hand.append(card)
            self.rng.shuffle(own_hand)

        public_message = f"{self.player_name(user_id)} 從 {self.player_name(target_id)} 手中抽了一張牌"
        if made_pair:
            public_message += "，並丟棄一對牌。"
        else:
            public_message += "。"
        self.log.append(public_message)

        remaining = [player.user_id for player in self.players if self.hands[player.user_id]]
        if len(remaining) <= 1:
            self.phase = Phase.FINISHED
            self.loser_id = remaining[0] if remaining else None
            if self.loser_id is not None:
                self.log.append(f"👻 {self.player_name(self.loser_id)} 拿著鬼牌，輸了這局。")
            else:
                self.log.append("牌全部配對完畢，這局平手。")
        else:
            self.turn_index = self._next_index(self.turn_index)
            self.turn_token += 1
        return card, made_pair

    def _discard_all_pairs(self, user_id: int) -> int:
        hand = self.hands[user_id]
        removed_pairs = 0
        for rank in set(card.rank for card in hand):
            same_rank = [card for card in hand if card.rank == rank]
            while len(same_rank) >= 2:
                hand.remove(same_rank.pop())
                hand.remove(same_rank.pop())
                removed_pairs += 1
        return removed_pairs

    def _next_index(self, index: int) -> int:
        for offset in range(1, len(self.players) + 1):
            candidate = (index + offset) % len(self.players)
            if self.hands.get(self.players[candidate].user_id):
                return candidate
        raise GameError("已經沒有可抽牌的玩家。")

    def _index_of(self, user_id: int) -> int:
        return next(index for index, player in enumerate(self.players) if player.user_id == user_id)

    def player_name(self, user_id: int) -> str:
        return next(player.name for player in self.players if player.user_id == user_id)


@dataclass(slots=True)
class NinetyNineGame:
    host_id: int
    hand_size: int = 5
    starting_total: int = 50
    include_jokers: bool = False
    party_mode: bool = False
    rng: random.Random = field(default_factory=random.Random)
    players: list[Player] = field(default_factory=list)
    hands: dict[int, list[Card]] = field(default_factory=dict)
    phase: Phase = Phase.LOBBY
    turn_index: int = 0
    direction: int = 1
    total: int = 50
    draw_pile: list[Card] = field(default_factory=list)
    discard_pile: list[Card] = field(default_factory=list)
    top_card: Card | None = None
    eliminated_ids: list[int] = field(default_factory=list)
    winner_id: int | None = None
    log: list[str] = field(default_factory=list)

    kind: str = "99"
    min_players: int = 2
    max_players: int = 8

    def join(self, user_id: int, name: str) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局已經開始。")
        if any(player.user_id == user_id for player in self.players):
            raise GameError("你已經在牌桌內。")
        if len(self.players) >= self.max_players:
            raise GameError("這桌已經滿了。")
        self.players.append(Player(user_id, name))

    def leave(self, user_id: int) -> None:
        if self.phase is not Phase.LOBBY:
            raise GameError("牌局開始後不能離桌。")
        if not any(player.user_id == user_id for player in self.players):
            raise GameError("你不在這桌。")
        self.players = [player for player in self.players if player.user_id != user_id]
        if self.host_id == user_id and self.players:
            self.host_id = self.players[0].user_id

    def validate_start(self, user_id: int) -> None:
        if user_id != self.host_id:
            raise GameError("只有房主可以開始。")
        if self.phase is Phase.PLAYING:
            raise GameError("牌局正在進行。")
        if not self.min_players <= len(self.players) <= self.max_players:
            raise GameError("99 需要 2～8 位玩家。")
        deck_size = 54 if self.include_jokers else 52
        if len(self.players) * self.hand_size >= deck_size:
            raise GameError("這個人數與起手牌數會用完整副牌，請減少起手牌或玩家。")

    def start(self, user_id: int) -> None:
        self.validate_start(user_id)
        self.rng.shuffle(self.players)
        deck = full_deck(include_jokers=self.include_jokers)
        self.rng.shuffle(deck)
        self.hands = {player.user_id: [] for player in self.players}
        for _ in range(self.hand_size):
            for player in self.players:
                self.hands[player.user_id].append(deck.pop())
        for hand in self.hands.values():
            sort_cards(hand)
        self.draw_pile = deck
        self.discard_pile = []
        self.top_card = None
        self.total = self.starting_total
        self.turn_index = 0
        self.direction = 1
        self.eliminated_ids = []
        self.winner_id = None
        self.phase = Phase.PLAYING
        self.log = [f"中央點數從 {self.total} 開始；每人起手 {self.hand_size} 張。"]
        self._eliminate_stuck_players()

    @property
    def current_player_id(self) -> int:
        return self.players[self.turn_index].user_id

    @property
    def active_players(self) -> list[Player]:
        return [player for player in self.players if player.user_id not in self.eliminated_ids]

    def hand(self, user_id: int) -> list[Card]:
        if user_id not in self.hands:
            raise GameError("你不在這桌。")
        return self.hands[user_id]

    def legal_moves(self, user_id: int) -> list[tuple[Card, str, int]]:
        moves: list[tuple[Card, str, int]] = []
        for card in self.hand(user_id):
            for operation, result in self._card_results(card):
                if 0 <= result <= 99:
                    moves.append((card, operation, result))
        return moves

    def play(
        self,
        user_id: int,
        card_code: str,
        operation: str,
        target_id: int | None = None,
    ) -> str:
        self._require_turn(user_id)
        chosen = next(
            (
                (card, move_operation, result)
                for card, move_operation, result in self.legal_moves(user_id)
                if card.code == card_code and move_operation == operation
            ),
            None,
        )
        if chosen is None:
            raise GameError("這張牌或加減選項目前不能使用。")
        card, _, result = chosen
        active_ids = {player.user_id for player in self.active_players}
        if operation == "choose" and target_id not in active_ids:
            raise GameError("請指定仍在遊戲中的玩家。")
        if operation == "swap" and (
            target_id not in active_ids or target_id == user_id
        ):
            raise GameError("請指定另一位仍在遊戲中的玩家交換手牌。")
        self.hands[user_id].remove(card)
        if self.top_card is not None:
            self.discard_pile.append(self.top_card)
        self.top_card = card
        before = self.total
        self.total = result
        effect = self._effect_text(card, operation, before, result)
        message = f"{self.player_name(user_id)} 出了 {card.label}：{effect}。"
        self.log.append(message)

        self._draw_to_hand(user_id)
        if operation == "rotate":
            self._rotate_hands_counterclockwise()
            self.log.append("全員手牌已依逆時針方向輪轉。")
        elif operation == "swap":
            assert target_id is not None
            self.hands[user_id], self.hands[target_id] = (
                self.hands[target_id], self.hands[user_id]
            )
            self.log.append(
                f"{self.player_name(user_id)} 與 {self.player_name(target_id)} 交換整手牌。"
            )

        if operation == "choose":
            assert target_id is not None
            self.turn_index = next(
                index for index, player in enumerate(self.players) if player.user_id == target_id
            )
        else:
            if operation == "reverse":
                self.direction *= -1
            self._advance_turn()
        self._eliminate_stuck_players()
        return message

    def _card_results(self, card: Card) -> list[tuple[str, int]]:
        if card.suit == "X" or (card.rank == 14 and card.suit == "S"):
            return [("zero", 0)]
        if card.rank == 14:
            if self.party_mode:
                return [("rotate", self.total)]
            return [("plus", self.total + 1)]
        if card.rank == 4:
            return [("reverse", self.total)]
        if card.rank == 5:
            return [("choose", self.total)]
        if card.rank == 7 and self.party_mode:
            return [("swap", self.total)]
        if 2 <= card.rank <= 9:
            return [("plus", self.total + card.rank)]
        if card.rank == 10:
            return [("plus", self.total + 10), ("minus", self.total - 10)]
        if card.rank == 11:
            return [("pass", self.total)]
        if card.rank == 12:
            return [("plus", self.total + 20), ("minus", self.total - 20)]
        if card.rank == 13:
            return [("set", 99)]
        return []

    @staticmethod
    def _effect_text(card: Card, operation: str, before: int, result: int) -> str:
        if operation == "zero":
            return f"歸零（{before} → 0）"
        if operation == "pass":
            return f"Pass，點數維持 {result}"
        if operation == "reverse":
            return f"反轉出牌方向，點數維持 {result}"
        if operation == "choose":
            return f"指定下一位玩家，點數維持 {result}"
        if operation == "swap":
            return f"指定交換手牌，點數維持 {result}"
        if operation == "rotate":
            return f"全員逆時針輪轉手牌，點數維持 {result}"
        if operation == "set":
            return f"中央點數設為 99（{before} → 99）"
        sign = "+" if operation == "plus" else "−"
        amount = abs(result - before)
        return f"{sign}{amount}（{before} → {result}）"

    def _draw_to_hand(self, user_id: int) -> None:
        if not self.draw_pile and self.discard_pile:
            self.rng.shuffle(self.discard_pile)
            self.draw_pile = self.discard_pile
            self.discard_pile = []
            self.log.append("抽牌堆用完，已將棄牌洗回。")
        if self.draw_pile:
            self.hands[user_id].append(self.draw_pile.pop())
            sort_cards(self.hands[user_id])

    def _advance_turn(self) -> None:
        for offset in range(1, len(self.players) + 1):
            candidate = (self.turn_index + (offset * self.direction)) % len(self.players)
            if self.players[candidate].user_id not in self.eliminated_ids:
                self.turn_index = candidate
                return

    def _rotate_hands_counterclockwise(self) -> None:
        active_indices = [
            index
            for index, player in enumerate(self.players)
            if player.user_id not in self.eliminated_ids
        ]
        original = {
            self.players[index].user_id: self.hands[self.players[index].user_id]
            for index in active_indices
        }
        for position, index in enumerate(active_indices):
            receiver_id = self.players[index].user_id
            clockwise_index = active_indices[(position + 1) % len(active_indices)]
            giver_id = self.players[clockwise_index].user_id
            self.hands[receiver_id] = original[giver_id]

    def _eliminate_stuck_players(self) -> None:
        while self.phase is Phase.PLAYING:
            active = self.active_players
            if len(active) <= 1:
                self.winner_id = active[0].user_id if active else None
                self.phase = Phase.FINISHED
                if self.winner_id is not None:
                    self.log.append(f"{self.player_name(self.winner_id)} 是最後留下的玩家，獲勝！")
                return
            user_id = self.current_player_id
            if self.hands[user_id] and self.legal_moves(user_id):
                return
            self.eliminated_ids.append(user_id)
            self.discard_pile.extend(self.hands[user_id])
            self.hands[user_id] = []
            self.log.append(f"{self.player_name(user_id)} 沒有合法牌可出，淘汰。")
            self._advance_turn()

    def _require_turn(self, user_id: int) -> None:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if user_id != self.current_player_id:
            raise GameError(f"還沒輪到你，現在是 {self.player_name(self.current_player_id)}。")

    def player_name(self, user_id: int) -> str:
        return next(player.name for player in self.players if player.user_id == user_id)


CardGame = BigTwoGame | OldMaidGame | NinetyNineGame
