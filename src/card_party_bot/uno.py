from __future__ import annotations

import random
from dataclasses import dataclass, field

from .games import GameError, Phase, Player


COLORS = ("red", "yellow", "green", "blue")
COLOR_NAMES = {"red": "紅", "yellow": "黃", "green": "綠", "blue": "藍"}
SYMBOL_NAMES = {
    "skip": "Skip",
    "reverse": "Reverse",
    "draw2": "+2",
    "wild": "Wild",
    "wild4": "Wild +4",
    "shuffle": "Wild Shuffle Hands",
}
MODES = {"normal", "jump_in", "combo", "party"}
MODE_NAMES = {
    "normal": "一般模式",
    "jump_in": "Jump-In 模式",
    "combo": "連出模式",
    "party": "Party 模式",
}


@dataclass(frozen=True, slots=True)
class UnoCard:
    color: str | None
    symbol: str
    serial: int

    @property
    def uid(self) -> str:
        return f"{self.color or 'black'}:{self.symbol}:{self.serial}"

    @property
    def face(self) -> tuple[str | None, str]:
        return self.color, self.symbol

    @property
    def label(self) -> str:
        symbol = SYMBOL_NAMES.get(self.symbol, self.symbol)
        return f"{COLOR_NAMES[self.color]} {symbol}" if self.color else symbol

    @property
    def is_wild(self) -> bool:
        return self.color is None

    @property
    def is_draw(self) -> bool:
        return self.symbol in {"draw2", "wild4"}


def build_uno_deck(*, party: bool = False) -> list[UnoCard]:
    cards: list[UnoCard] = []
    serial = 0

    def add(color: str | None, symbol: str) -> None:
        nonlocal serial
        cards.append(UnoCard(color, symbol, serial))
        serial += 1

    for color in COLORS:
        add(color, "0")
        for symbol in [*(str(number) for number in range(1, 10)), "skip", "reverse", "draw2"]:
            add(color, symbol)
            add(color, symbol)
    for _ in range(4):
        add(None, "wild")
        add(None, "wild4")
    if party:
        add(None, "shuffle")
    return cards


def uno_cards_text(cards: list[UnoCard]) -> str:
    return "　".join(card.label for card in cards) or "（沒有牌）"


@dataclass(slots=True)
class UnoGame:
    host_id: int
    mode: str = "normal"
    draw_stacking: bool = True
    cross_stacking: bool = False
    draw_to_play: bool = True
    challenge_enabled: bool = True
    penalty: int = 2
    rng: random.Random = field(default_factory=random.Random)
    players: list[Player] = field(default_factory=list)
    hands: dict[int, list[UnoCard]] = field(default_factory=dict)
    phase: Phase = Phase.LOBBY
    turn_index: int = 0
    direction: int = 1
    draw_pile: list[UnoCard] = field(default_factory=list)
    discard_pile: list[UnoCard] = field(default_factory=list)
    current_color: str | None = None
    pending_draw_count: int = 0
    pending_draw_type: str | None = None
    wdf_player_id: int | None = None
    wdf_target_id: int | None = None
    wdf_had_color: bool | None = None
    uno_candidate_id: int | None = None
    uno_declared: bool = False
    false_uno_caller_id: int | None = None
    drawn_card_uid: str | None = None
    needs_initial_color: bool = False
    winner_id: int | None = None
    loser_id: int | None = None
    log: list[str] = field(default_factory=list)

    kind: str = "UNO"
    min_players: int = 2
    max_players: int = 10

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"Unknown UNO mode: {self.mode}")
        if not 1 <= self.penalty <= 20:
            raise ValueError("UNO penalty must be between 1 and 20")

    @property
    def mode_name(self) -> str:
        return MODE_NAMES[self.mode]

    @property
    def current_player_id(self) -> int:
        return self.players[self.turn_index].user_id

    @property
    def top_card(self) -> UnoCard | None:
        return self.discard_pile[-1] if self.discard_pile else None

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
            raise GameError("UNO 需要 2～10 位玩家。")

    def start(self, user_id: int) -> None:
        self.validate_start(user_id)
        self.rng.shuffle(self.players)
        deck = build_uno_deck(party=self.mode == "party")
        self.rng.shuffle(deck)
        self.hands = {player.user_id: [] for player in self.players}
        for _ in range(7):
            for player in self.players:
                self.hands[player.user_id].append(deck.pop())
        self.draw_pile = deck
        self.discard_pile = [self.draw_pile.pop()]
        self.turn_index = 0
        self.direction = 1
        self.pending_draw_count = 0
        self.pending_draw_type = None
        self._clear_wdf()
        self._clear_uno_window()
        self.drawn_card_uid = None
        self.winner_id = None
        self.loser_id = None
        self.phase = Phase.PLAYING
        self.needs_initial_color = self.top_card.is_wild if self.top_card else False
        self.current_color = None if self.needs_initial_color else self.top_card.color
        self.log = [
            f"隨機順序完成，由 {self.player_name(self.current_player_id)} 先出。",
            f"起始牌是 {self.top_card.label}。",
        ]
        if self.needs_initial_color:
            self.log.append("起始牌是黑牌，第一位玩家必須先選擇顏色。")

    def hand(self, user_id: int) -> list[UnoCard]:
        if user_id not in self.hands:
            raise GameError("你不在這桌。")
        return self.hands[user_id]

    def player_name(self, user_id: int) -> str:
        return next(player.name for player in self.players if player.user_id == user_id)

    def choose_initial_color(self, user_id: int, color: str) -> str:
        self._require_turn(user_id)
        if not self.needs_initial_color:
            raise GameError("目前不需要選擇起始顏色。")
        self._validate_color(color)
        self.current_color = color
        self.needs_initial_color = False
        message = f"{self.player_name(user_id)} 選擇以{COLOR_NAMES[color]}色開始。"
        self.log.append(message)
        return message

    def legal_cards(self, user_id: int, *, allow_jump: bool = True) -> list[UnoCard]:
        hand = self.hand(user_id)
        if self.phase is not Phase.PLAYING or self.needs_initial_color:
            return []
        if user_id != self.current_player_id:
            if self.mode != "jump_in" or not allow_jump or self.top_card is None:
                return []
            return [card for card in hand if card.face == self.top_card.face]
        if self.drawn_card_uid is not None:
            return [card for card in hand if card.uid == self.drawn_card_uid and self._is_legal(card)]
        return [card for card in hand if self._is_legal(card)]

    def _is_legal(self, card: UnoCard) -> bool:
        if self.pending_draw_count:
            if not self.draw_stacking or not card.is_draw:
                return False
            if self.cross_stacking:
                return True
            return card.symbol == self.pending_draw_type
        top = self.top_card
        if top is None:
            return True
        return (
            card.is_wild
            or card.color == self.current_color
            or card.symbol == top.symbol
        )

    def play(
        self,
        user_id: int,
        card_uids: list[str],
        *,
        chosen_color: str | None = None,
        target_id: int | None = None,
    ) -> str:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if self.needs_initial_color:
            raise GameError("請由第一位玩家先選擇起始顏色。")
        if not card_uids or len(set(card_uids)) != len(card_uids):
            raise GameError("請選擇有效且不重複的牌。")

        jump_in = user_id != self.current_player_id
        legal = {card.uid: card for card in self.legal_cards(user_id)}
        hand_by_uid = {card.uid: card for card in self.hand(user_id)}
        if any(uid not in hand_by_uid for uid in card_uids):
            raise GameError("選取的牌已失效，請重新打開手牌。")
        cards = [hand_by_uid[uid] for uid in card_uids]

        if jump_in:
            if len(cards) != 1 or cards[0].uid not in legal:
                raise GameError("Jump-In 必須打出與頂牌完全相同的一張牌。")
        elif self.mode == "combo":
            self._validate_combo(cards, legal)
        elif len(cards) != 1 or cards[0].uid not in legal:
            raise GameError("這張牌目前不能打出。")

        if self.drawn_card_uid is not None and (
            len(cards) != 1 or cards[0].uid != self.drawn_card_uid
        ):
            raise GameError("抽牌後只能立即打出剛抽到的那張牌。")

        wilds = [card for card in cards if card.is_wild]
        if wilds:
            if len(cards) != 1:
                raise GameError("黑牌一次只能出一張。")
            self._validate_color(chosen_color)
        elif chosen_color is not None:
            raise GameError("只有黑牌需要選擇顏色。")

        if self.mode == "party" and cards[0].symbol == "7":
            valid_targets = {player.user_id for player in self.players if player.user_id != user_id}
            if target_id not in valid_targets:
                raise GameError("打出 7 時必須指定另一位玩家交換手牌。")
        elif target_id is not None:
            raise GameError("這張牌不需要指定玩家。")

        if len(self.hands[user_id]) == 1 and (
            self.uno_candidate_id != user_id or not self.uno_declared
        ):
            raise GameError("打出最後一張牌前，請先按「UNO！」。")

        self._close_uno_window_for_action(user_id)
        if jump_in:
            self.turn_index = self._index_of(user_id)
            if cards[0].symbol in {"skip", "reverse", "draw2", "wild4"}:
                self.pending_draw_count = 0
                self.pending_draw_type = None
                self._clear_wdf()

        previous_color = self.current_color
        if self.pending_draw_count:
            self._clear_wdf()
        for card in cards:
            self.hands[user_id].remove(card)
            self.discard_pile.append(card)
        self.drawn_card_uid = None

        step_count = 1
        for card in cards:
            if card.is_wild:
                self.current_color = chosen_color
            else:
                self.current_color = card.color
            if card.symbol == "skip":
                step_count += 1
            elif card.symbol == "reverse":
                self.direction *= -1
                if len(self.players) == 2:
                    step_count += 1
            elif card.symbol == "draw2":
                self.pending_draw_count += 2
                self.pending_draw_type = "draw2"

        first = cards[0]
        if first.symbol == "wild4":
            self.pending_draw_count += 4
            self.pending_draw_type = "wild4"
            self.wdf_player_id = user_id
            self.wdf_had_color = any(
                card.color == previous_color for card in self.hands[user_id] if card.color
            )
        if self.mode == "party" and first.symbol == "7":
            assert target_id is not None
            self.hands[user_id], self.hands[target_id] = self.hands[target_id], self.hands[user_id]
        elif self.mode == "party" and first.symbol == "0":
            self._rotate_hands()
        elif self.mode == "party" and first.symbol == "shuffle":
            self._shuffle_hands(user_id)

        self._advance(step_count)
        if first.symbol == "wild4":
            self.wdf_target_id = self.current_player_id

        if not self.hands[user_id]:
            self._finish(user_id)
        elif len(self.hands[user_id]) == 1:
            self.uno_candidate_id = user_id
            self.uno_declared = False

        names = "、".join(card.label for card in cards)
        prefix = "Jump-In！" if jump_in else ""
        message = f"{prefix}{self.player_name(user_id)} 打出 {names}。"
        if chosen_color:
            message += f" 指定{COLOR_NAMES[chosen_color]}色。"
        if self.mode == "party" and first.symbol == "7" and target_id is not None:
            message += f" 與 {self.player_name(target_id)} 交換整副手牌。"
        elif self.mode == "party" and first.symbol == "0":
            message += " 全員手牌依目前方向輪轉。"
        elif self.mode == "party" and first.symbol == "shuffle":
            message += " 所有手牌已重新洗牌並發完。"
        message += f" {self.player_name(user_id)} 目前手上還有 {len(self.hands[user_id])} 張牌。"
        self.log.append(message)
        return message

    def draw(self, user_id: int) -> tuple[list[UnoCard], str]:
        self._require_turn(user_id)
        if self.needs_initial_color:
            raise GameError("請先選擇起始顏色。")
        if self.drawn_card_uid is not None:
            raise GameError("你已抽過牌；請打出剛抽到的牌或結束回合。")
        self._close_uno_window_for_action(user_id)
        amount = self.pending_draw_count or 1
        drawn = self._draw_cards(user_id, amount)
        if self.uno_candidate_id == user_id and len(self.hands[user_id]) != 1:
            self._clear_uno_window()
        if self.pending_draw_count:
            self.pending_draw_count = 0
            self.pending_draw_type = None
            self._clear_wdf()
            self._advance(1)
            message = f"{self.player_name(user_id)} 接受罰抽 {len(drawn)} 張並失去回合。"
        elif drawn and self.draw_to_play and self._is_legal(drawn[0]):
            self.drawn_card_uid = drawn[0].uid
            message = f"{self.player_name(user_id)} 抽了一張牌，可選擇立即打出或結束回合。"
        else:
            self._advance(1)
            message = f"{self.player_name(user_id)} 抽了一張牌並結束回合。"
        self.log.append(message)
        return drawn, message

    def finish_draw(self, user_id: int) -> str:
        self._require_turn(user_id)
        if self.drawn_card_uid is None:
            raise GameError("目前沒有等待處理的抽牌。")
        self.drawn_card_uid = None
        self._advance(1)
        message = f"{self.player_name(user_id)} 保留抽到的牌並結束回合。"
        self.log.append(message)
        return message

    def call_uno(self, user_id: int) -> str:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的 UNO 牌局。")
        hand = self.hand(user_id)
        if len(hand) != 1:
            self.false_uno_caller_id = user_id
            message = f"{self.player_name(user_id)} 喊了 UNO！"
            self.log.append(message)
            return message
        if (
            self.uno_candidate_id not in {None, user_id}
            and user_id != self.current_player_id
            and self.mode != "jump_in"
        ):
            raise GameError("還沒輪到你宣告 UNO。")
        if self.uno_candidate_id == user_id and self.uno_declared:
            raise GameError("你已經喊過 UNO。")
        self.false_uno_caller_id = None
        self.uno_candidate_id = user_id
        self.uno_declared = True
        message = f"{self.player_name(user_id)} 喊了 UNO！"
        self.log.append(message)
        return message

    def catch_uno(self, user_id: int) -> tuple[int, str]:
        if self.false_uno_caller_id is not None:
            offender = self.false_uno_caller_id
            if offender == user_id:
                raise GameError("不能抓自己亂喊 UNO。")
            self._draw_cards(offender, self.penalty)
            self.false_uno_caller_id = None
            message = (
                f"{self.player_name(user_id)} 抓到 {self.player_name(offender)} 亂喊 UNO；"
                f"後者罰抽 {self.penalty} 張。"
            )
            self.log.append(message)
            return offender, message
        offender = self.uno_candidate_id
        if offender is None or self.uno_declared or len(self.hand(offender)) != 1:
            raise GameError("目前沒有人可以被抓漏喊 UNO。")
        if offender == user_id:
            raise GameError("不能抓自己漏喊 UNO。")
        self._draw_cards(offender, self.penalty)
        self._clear_uno_window()
        message = f"{self.player_name(user_id)} 抓到 {self.player_name(offender)} 漏喊 UNO；後者罰抽 {self.penalty} 張。"
        self.log.append(message)
        return offender, message

    def challenge_wild4(self, user_id: int) -> tuple[bool, int, str]:
        self._require_turn(user_id)
        if not self.challenge_enabled:
            raise GameError("本局未啟用 Wild +4 Challenge。")
        if self.wdf_target_id != user_id or self.wdf_player_id is None:
            raise GameError("目前沒有可質疑的 Wild +4。")
        self._close_uno_window_for_action(user_id)
        offender = self.wdf_player_id
        success = bool(self.wdf_had_color)
        if success:
            amount = self.penalty
            self._draw_cards(offender, amount)
            message = f"Challenge 成功！{self.player_name(offender)} 當時仍有同色牌，罰抽 {amount} 張；{self.player_name(user_id)} 繼續出牌。"
            self.pending_draw_count = 0
            self.pending_draw_type = None
        else:
            amount = self.pending_draw_count + self.penalty
            self._draw_cards(user_id, amount)
            message = f"Challenge 失敗！{self.player_name(user_id)} 共抽 {amount} 張並失去回合。"
            self.pending_draw_count = 0
            self.pending_draw_type = None
            self._advance(1)
        self._clear_wdf()
        self.log.append(message)
        return success, amount, message

    def _validate_combo(self, cards: list[UnoCard], legal: dict[str, UnoCard]) -> None:
        if cards[0].uid not in legal:
            raise GameError("連出的第一張必須能合法接在頂牌上。")
        if any(card.is_wild for card in cards):
            if len(cards) != 1:
                raise GameError("Wild 與 Wild +4 不能連出。")
            return
        symbol = cards[0].symbol
        if any(card.symbol != symbol for card in cards[1:]):
            raise GameError("連出牌必須具有相同數字或相同 Action symbol。")

    def _require_turn(self, user_id: int) -> None:
        if self.phase is not Phase.PLAYING:
            raise GameError("目前沒有進行中的牌局。")
        if user_id != self.current_player_id:
            raise GameError(f"還沒輪到你，現在是 {self.player_name(self.current_player_id)}。")

    def _draw_cards(self, user_id: int, amount: int) -> list[UnoCard]:
        drawn: list[UnoCard] = []
        for _ in range(amount):
            if not self.draw_pile:
                if len(self.discard_pile) <= 1:
                    break
                top = self.discard_pile.pop()
                self.draw_pile = self.discard_pile
                self.discard_pile = [top]
                self.rng.shuffle(self.draw_pile)
                self.log.append("抽牌堆用完，已保留頂牌並將其餘棄牌洗回。")
            card = self.draw_pile.pop()
            self.hands[user_id].append(card)
            drawn.append(card)
        return drawn

    def _advance(self, steps: int) -> None:
        self.turn_index = (self.turn_index + steps * self.direction) % len(self.players)

    def _index_of(self, user_id: int) -> int:
        return next(index for index, player in enumerate(self.players) if player.user_id == user_id)

    def _rotate_hands(self) -> None:
        order = [player.user_id for player in self.players]
        old = {uid: self.hands[uid] for uid in order}
        for index, uid in enumerate(order):
            giver = order[(index - self.direction) % len(order)]
            self.hands[uid] = old[giver]

    def _shuffle_hands(self, actor_id: int) -> None:
        cards = [card for player in self.players for card in self.hands[player.user_id]]
        self.rng.shuffle(cards)
        self.hands = {player.user_id: [] for player in self.players}
        start = (self._index_of(actor_id) + self.direction) % len(self.players)
        order = [
            self.players[(start + offset * self.direction) % len(self.players)].user_id
            for offset in range(len(self.players))
        ]
        for index, card in enumerate(cards):
            self.hands[order[index % len(order)]].append(card)

    def _finish(self, winner_id: int) -> None:
        self.winner_id = winner_id
        candidates = [
            player.user_id for player in self.players if player.user_id != winner_id
        ]
        if candidates:
            maximum = max(len(self.hands[uid]) for uid in candidates)
            tied = [uid for uid in candidates if len(self.hands[uid]) == maximum]
            self.loser_id = self.rng.choice(tied)
        self.phase = Phase.FINISHED

    def _close_uno_window_for_action(self, actor_id: int) -> None:
        del actor_id
        self.false_uno_caller_id = None
        if self.uno_candidate_id is not None:
            if (
                self.uno_declared
                and self.uno_candidate_id in self.hands
                and len(self.hands[self.uno_candidate_id]) == 1
            ):
                return
            self._clear_uno_window()

    def _clear_uno_window(self) -> None:
        self.uno_candidate_id = None
        self.uno_declared = False
        self.false_uno_caller_id = None

    def _clear_wdf(self) -> None:
        self.wdf_player_id = None
        self.wdf_target_id = None
        self.wdf_had_color = None

    @staticmethod
    def _validate_color(color: str | None) -> None:
        if color not in COLORS:
            raise GameError("請選擇紅、黃、綠、藍其中一色。")
