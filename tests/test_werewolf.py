from __future__ import annotations

import random

import pytest

from card_party_bot.games import GameError, Player
from card_party_bot.werewolf import (
    Role,
    WerewolfGame,
    WerewolfPhase,
    WerewolfRules,
    role_template,
)


def test_common_role_templates_and_five_player_exception() -> None:
    five = role_template(5, False)
    assert five.count(Role.WEREWOLF) == 2
    assert Role.SEER not in five
    six = role_template(6, False)
    assert six.count(Role.WEREWOLF) == 2
    assert six.count(Role.SEER) == 1
    nine_forest = role_template(9, True)
    assert nine_forest.count(Role.WEREWOLF) == 3
    assert {Role.SEER, Role.WITCH, Role.HUNTER}.issubset(nine_forest)


def manual_game(rules: WerewolfRules | None = None) -> WerewolfGame:
    game = WerewolfGame(1, rules or WerewolfRules(), rng=random.Random(4))
    game.players = [Player(i, f"P{i}") for i in range(1, 6)]
    game.roles = {
        1: Role.WEREWOLF,
        2: Role.WEREWOLF,
        3: Role.SEER,
        4: Role.WITCH,
        5: Role.HUNTER,
    }
    game.alive_ids = {1, 2, 3, 4, 5}
    game.phase = WerewolfPhase.NIGHT_ACTIONS
    game.day_number = 1
    return game


def test_wolf_cannot_target_wolf() -> None:
    game = manual_game()
    with pytest.raises(GameError):
        game.wolf_vote(1, 2)


def test_wolf_tie_no_kill_completes_vote() -> None:
    game = manual_game(WerewolfRules(wolf_tie="no_kill"))
    game.wolf_vote(1, 3)
    game.wolf_vote(2, 4)
    assert game.wolf_vote_complete
    assert game.wolf_target_id is None


def test_seer_camp_mode_distinguishes_literal_villager() -> None:
    game = manual_game(WerewolfRules(seer_mode="camp"))
    assert game.seer_check(3, 4) == "非平民"


def test_witch_can_self_save_only_first_night() -> None:
    game = manual_game()
    game.wolf_target_id = 4
    assert game.wolf_vote_complete
    game.witch_choose(4, "save")
    assert game.witch_target_id == 4
    game.witch_action = None
    game.witch_antidote_used = False
    game.day_number = 2
    with pytest.raises(GameError):
        game.witch_choose(4, "save")


def test_day_vote_allows_self_vote_and_tie_exiles_nobody() -> None:
    game = manual_game()
    game.phase = WerewolfPhase.VOTING
    game.day_vote(1, 1)
    game.day_vote(2, 2)
    game.day_vote(3, 3)
    game.day_vote(4, 4)
    result = game.day_vote(5, 5)
    assert result is None
    assert game.alive_ids == {1, 2, 3, 4, 5}


def test_slaughter_win_not_parity() -> None:
    game = manual_game()
    game.alive_ids = {1, 3}
    assert game._check_win() is None
    game.alive_ids = {1}
    assert game._check_win() == "werewolves"


def test_poisoned_hunter_is_queued_and_can_shoot() -> None:
    game = manual_game()
    game.roles[4] = Role.VILLAGER
    game.wolf_target_id = 3
    game.seer_target_id = 1
    game.witch_action = "poison"
    game.witch_target_id = 5
    game.resolve_night()
    deaths = game.reveal_deaths()
    assert 5 in deaths
    assert game.hunter_queue == [5]
    game.hunter_shoot(5, 1)
    assert 1 not in game.alive_ids
