import random
import unittest

from card_party_bot.games import GameError, Phase, Player
from card_party_bot.session_store import deserialize_game, serialize_game
from card_party_bot.uno import UnoCard, UnoGame, build_uno_deck


def card(color: str | None, symbol: str, serial: int) -> UnoCard:
    return UnoCard(color, symbol, serial)


def playing_game(mode: str = "normal", **settings) -> UnoGame:
    game = UnoGame(1, mode=mode, rng=random.Random(7), **settings)
    game.players = [Player(1, "一"), Player(2, "二"), Player(3, "三")]
    game.hands = {
        1: [card("red", "5", 1), card("blue", "skip", 2)],
        2: [card("yellow", "5", 3), card("green", "2", 4)],
        3: [card("red", "7", 5), card(None, "wild", 6)],
    }
    game.phase = Phase.PLAYING
    game.discard_pile = [card("red", "9", 90)]
    game.draw_pile = [card("blue", "1", 20), card("green", "4", 21)]
    game.current_color = "red"
    return game


class UnoGameTest(unittest.TestCase):
    def test_deck_sizes_and_no_customizable_cards(self) -> None:
        normal = build_uno_deck()
        party = build_uno_deck(party=True)
        self.assertEqual(len(normal), 108)
        self.assertEqual(len(party), 109)
        self.assertEqual(sum(c.symbol == "shuffle" for c in party), 1)
        self.assertFalse(any(c.symbol == "custom" for c in party))

    def test_start_deals_seven_and_randomizes_order(self) -> None:
        game = UnoGame(1, rng=random.Random(3))
        for uid in range(1, 5):
            game.join(uid, str(uid))
        game.start(1)
        self.assertEqual([len(hand) for hand in game.hands.values()], [7] * 4)
        self.assertEqual(len(game.draw_pile) + len(game.discard_pile), 80)
        self.assertEqual(game.phase, Phase.PLAYING)

    def test_basic_play_by_color_and_win(self) -> None:
        game = playing_game()
        game.hands[1] = [card("red", "5", 1)]
        with self.assertRaisesRegex(GameError, "先按「UNO"):
            game.play(1, ["red:5:1"])
        game.call_uno(1)
        message = game.play(1, ["red:5:1"])
        self.assertIn("紅 5", message)
        self.assertIn("還有 0 張牌", message)
        self.assertEqual(game.winner_id, 1)
        self.assertEqual(game.phase, Phase.FINISHED)

    def test_play_message_announces_remaining_card_count(self) -> None:
        game = playing_game()
        game.hands[1] = [card("red", "5", 1), card("blue", "1", 80)]
        message = game.play(1, ["red:5:1"])
        self.assertIn("一 目前手上還有 1 張牌", message)

    def test_false_uno_call_can_be_caught(self) -> None:
        game = playing_game(penalty=2)
        message = game.call_uno(1)
        self.assertEqual(message, "一 喊了 UNO！")
        offender, caught = game.catch_uno(2)
        self.assertEqual(offender, 1)
        self.assertIn("亂喊 UNO", caught)
        self.assertEqual(len(game.hands[1]), 4)

    def test_draw_two_stacks_then_draws_total(self) -> None:
        game = playing_game(draw_stacking=True)
        game.hands[1] = [card("red", "draw2", 30), card("blue", "3", 31)]
        game.hands[2] = [card("yellow", "draw2", 32), card("green", "6", 33)]
        game.play(1, ["red:draw2:30"])
        self.assertEqual(game.pending_draw_count, 2)
        game.play(2, ["yellow:draw2:32"])
        self.assertEqual(game.pending_draw_count, 4)
        drawn, _ = game.draw(3)
        self.assertEqual(len(drawn), 4)
        self.assertEqual(game.pending_draw_count, 0)
        self.assertEqual(game.current_player_id, 1)

    def test_wild_four_challenge_success(self) -> None:
        game = playing_game(challenge_enabled=True, penalty=2)
        game.hands[1] = [card(None, "wild4", 40), card("red", "2", 41)]
        game.play(1, ["black:wild4:40"], chosen_color="blue")
        self.assertEqual(game.wdf_target_id, 2)
        success, amount, _ = game.challenge_wild4(2)
        self.assertTrue(success)
        self.assertEqual(amount, 2)
        self.assertEqual(len(game.hands[1]), 3)
        self.assertEqual(game.current_player_id, 2)

    def test_combo_requires_same_symbol_and_accumulates_draw(self) -> None:
        game = playing_game("combo")
        game.hands[1] = [
            card("red", "draw2", 50),
            card("blue", "draw2", 51),
            card("green", "3", 52),
        ]
        game.play(1, ["red:draw2:50", "blue:draw2:51"])
        self.assertEqual(game.pending_draw_count, 4)
        self.assertEqual(game.current_color, "blue")

    def test_jump_in_exact_match_takes_turn_and_replaces_pending_effect(self) -> None:
        game = playing_game("jump_in")
        game.hands[1] = [card("red", "draw2", 60), card("yellow", "9", 64)]
        game.hands[2] = [card("green", "1", 61)]
        game.hands[3] = [card("red", "draw2", 62), card("blue", "2", 63)]
        game.play(1, ["red:draw2:60"])
        game.play(3, ["red:draw2:62"])
        self.assertEqual(game.pending_draw_count, 2)
        self.assertEqual(game.current_player_id, 1)

    def test_party_seven_swaps_whole_hands(self) -> None:
        game = playing_game("party")
        before_target = list(game.hands[2])
        game.hands[1] = [card("red", "7", 70), card("blue", "1", 71)]
        game.play(1, ["red:7:70"], target_id=2)
        self.assertEqual(game.hands[1], before_target)
        self.assertEqual(game.hands[2], [card("blue", "1", 71)])

    def test_uno_catch_uses_shared_penalty(self) -> None:
        game = playing_game(penalty=3)
        game.hands[1] = [card("red", "5", 1), card("blue", "1", 80)]
        game.play(1, ["red:5:1"])
        offender, _ = game.catch_uno(3)
        self.assertEqual(offender, 1)
        self.assertEqual(len(game.hands[1]), 4)

    def test_round_trip_serialization(self) -> None:
        game = playing_game("party", penalty=4)
        game.pending_draw_count = 2
        game.false_uno_caller_id = 3
        kind, state = serialize_game(game)
        restored = deserialize_game(kind, state)
        self.assertIsInstance(restored, UnoGame)
        self.assertEqual(kind, "uno_party")
        self.assertEqual(restored.mode, "party")
        self.assertEqual(restored.pending_draw_count, 2)
        self.assertEqual(restored.false_uno_caller_id, 3)
        self.assertEqual(restored.hands[1][0].label, "紅 5")

    def test_invalid_off_turn_play_outside_jump_in(self) -> None:
        game = playing_game()
        with self.assertRaises(GameError):
            game.play(2, ["yellow:5:3"])


if __name__ == "__main__":
    unittest.main()
