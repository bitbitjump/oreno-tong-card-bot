from __future__ import annotations

import random

import pytest

from card_party_bot.bluff import BluffGame, parse_claim
from card_party_bot.cards import Card
from card_party_bot.games import GameError, Phase


def started(mode: str = "free", **kwargs) -> BluffGame:
    game = BluffGame(1, mode=mode, rng=random.Random(7), **kwargs)
    game.join(1, "甲")
    game.join(2, "乙")
    game.start(1)
    return game


def test_parse_multi_rank_claim() -> None:
    assert parse_claim("A*2 4*1") == {14: 2, 4: 1}
    with pytest.raises(GameError):
        parse_claim("A*3 K*2")


def test_opening_organize_reveals_real_four_of_kind() -> None:
    game = started()
    game.hands[1] = [Card(7, suit) for suit in "CDHS"] + [Card(9, "C")]
    game.hands[2] = [Card(8, "C")]
    groups = game.organize(1)
    assert len(groups) == 1
    assert {card.code for card in groups[0]} == {"7C", "7D", "7H", "7S"}
    assert [card.code for card in game.hands[1]] == ["9C"]


def test_joker_exactly_fulfils_free_claim() -> None:
    game = started()
    assert game._truthful([Card(14, "C"), Card(15, "X")], {14: 2})
    assert not game._truthful([Card(14, "C"), Card(15, "X")], {13: 2})


def test_only_next_player_can_challenge_and_liar_loses_chance() -> None:
    game = started(failure_limit=2)
    game.organized = True
    first, second = game.players
    game.hands[first.user_id] = [Card(3, "C"), Card(4, "C")]
    game.hands[second.user_id] = [Card(5, "C")]
    game.turn_index = 0
    game.play(first.user_id, ["3C"], "A*1")
    with pytest.raises(GameError):
        game.challenge(first.user_id)
    truthful, revealed, responsible, _ = game.challenge(second.user_id)
    assert not truthful
    assert [card.code for card in revealed] == ["3C"]
    assert responsible == first.user_id
    assert game.failure_chances[first.user_id] == 1


def test_last_hand_waits_for_challenge_window() -> None:
    game = started()
    game.organized = True
    first, second = game.players
    game.hands[first.user_id] = [Card(8, "C")]
    game.hands[second.user_id] = [Card(9, "C")]
    game.turn_index = 0
    game.play(first.user_id, ["8C"], "8*1")
    assert game.phase is Phase.PLAYING
    assert game.pending_winner_id == first.user_id
    game.accept(second.user_id)
    assert game.phase is Phase.FINISHED
    assert game.winner_id == first.user_id


def test_fixed_mode_uses_eighteen_cards_and_one_rank() -> None:
    game = started("fixed")
    assert sum(len(hand) for hand in game.hands.values()) == 18
    assert game.fixed_rank in {14, 11, 12, 13}
    assert game.organized


def test_roulette_requires_arm_and_uses_one_in_six() -> None:
    game = started(russian_roulette=True)
    game.organized = True
    first, second = game.players
    game.hands[first.user_id] = [Card(3, "C"), Card(4, "C")]
    game.hands[second.user_id] = [Card(5, "C")]
    game.turn_index = 0
    game.play(first.user_id, ["3C"], "A*1")
    game.challenge(second.user_id)
    assert game.roulette_queue == [first.user_id]
    with pytest.raises(GameError):
        game.pull_trigger(first.user_id)

    class Shot:
        @staticmethod
        def randrange(_: int) -> int:
            return 0

    game.rng = Shot()  # type: ignore[assignment]
    game.arm(first.user_id)
    assert game.pull_trigger(first.user_id)
    assert game.loser_id == first.user_id


def test_double_joker_batch_randomly_selects_first_loser_after_all_shots() -> None:
    game = BluffGame(1, russian_roulette=True, rng=random.Random(1))
    for user_id in (1, 2, 3):
        game.join(user_id, str(user_id))
    game.start(1)
    game.pending_double_joker = True
    game.pending_truthful = True
    game.roulette_queue = [1, 2]
    game.responsibility_id = 1

    class Shots:
        @staticmethod
        def randrange(_: int) -> int:
            return 0

        @staticmethod
        def choice(items):
            return items[-1]

    game.rng = Shots()  # type: ignore[assignment]
    game.arm(1)
    assert game.pull_trigger(1)
    assert game.loser_id is None
    game.arm(2)
    assert game.pull_trigger(2)
    assert game.loser_id == 2
