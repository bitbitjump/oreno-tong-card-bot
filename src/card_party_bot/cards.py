from __future__ import annotations

from dataclasses import dataclass


RANKS = tuple(range(3, 15)) + (2,)
SUITS = ("C", "D", "H", "S")
JOKER_RANKS = (15, 16)
RANK_TEXT = {
    **{rank: str(rank) for rank in range(3, 11)},
    11: "J",
    12: "Q",
    13: "K",
    14: "A",
    2: "2",
    15: "小王",
    16: "大王",
    17: "鬼牌",
}
SUIT_TEXT = {"D": "♦", "C": "♣", "H": "♥", "S": "♠", "X": ""}
RANK_POWER = {
    **{rank: index for index, rank in enumerate(RANKS)},
    15: len(RANKS),
    16: len(RANKS) + 1,
    17: len(RANKS) + 2,
}
SUIT_POWER = {**{suit: index for index, suit in enumerate(SUITS)}, "X": 0}


@dataclass(frozen=True, slots=True)
class Card:
    rank: int
    suit: str

    @property
    def code(self) -> str:
        return f"{self.rank}{self.suit}"

    @property
    def label(self) -> str:
        return f"{SUIT_TEXT[self.suit]}{RANK_TEXT[self.rank]}"

    @property
    def sort_key(self) -> tuple[int, int]:
        return (RANK_POWER[self.rank], SUIT_POWER[self.suit])


def full_deck(*, include_jokers: bool = False) -> list[Card]:
    deck = [Card(rank, suit) for rank in RANKS for suit in SUITS]
    if include_jokers:
        deck.extend(Card(rank, "X") for rank in JOKER_RANKS)
    return deck


def sort_cards(cards: list[Card]) -> None:
    cards.sort(key=lambda card: card.sort_key)


def cards_text(cards: list[Card]) -> str:
    return "　".join(card.label for card in sorted(cards, key=lambda card: card.sort_key)) or "（空）"
