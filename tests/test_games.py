import random
import unittest

from card_party_bot.cards import Card
from card_party_bot.games import (
    BigTwoGame,
    CheatGame,
    GameError,
    NinetyNineGame,
    OldMaidGame,
    Phase,
    Player,
    classify_big_two,
)


def cards(spec: str) -> list[Card]:
    result = []
    named_ranks = {"J": 11, "Q": 12, "K": 13, "A": 14}
    for token in spec.split():
        rank_text, suit = token[:-1], token[-1]
        rank = int(rank_text) if rank_text.isdigit() else named_ranks[rank_text]
        result.append(Card(rank, suit))
    return result


def make_big_two() -> BigTwoGame:
    game = BigTwoGame(1, rng=random.Random(1))
    game.players = [Player(1, "甲"), Player(2, "乙"), Player(3, "丙")]
    game.phase = Phase.PLAYING
    game.turn_index = 0
    game.hands = {1: cards("3C 5C"), 2: cards("4C 6C"), 3: cards("7C 8C")}
    return game


class BigTwoRulesTest(unittest.TestCase):
    def test_single_and_pair_use_club_diamond_heart_spade_order(self) -> None:
        self.assertTrue(classify_big_two(cards("3D")).beats(classify_big_two(cards("3C"))))
        self.assertTrue(classify_big_two(cards("8C 8S")).beats(classify_big_two(cards("8C 8H"))))
        self.assertTrue(classify_big_two(cards("2C")).beats(classify_big_two(cards("AS"))))

    def test_five_card_category_order(self) -> None:
        straight = classify_big_two(cards("3C 4D 5H 6S 7C"))
        flush = classify_big_two(cards("3H 6H 9H JH KH"))
        full_house = classify_big_two(cards("7C 7D 7H 9C 9D"))
        four_kind = classify_big_two(cards("8C 8D 8H 8S 3C"))
        straight_flush = classify_big_two(cards("9S 10S JS QS KS"))
        self.assertTrue(flush.beats(straight))
        self.assertTrue(full_house.beats(flush))
        self.assertTrue(four_kind.beats(full_house))
        self.assertTrue(straight_flush.beats(four_kind))

    def test_straight_follows_big_two_rank_order(self) -> None:
        ten_to_ace = classify_big_two(cards("10C JD QH KS AC"))
        jack_to_two = classify_big_two(cards("JC QD KH AS 2C"))
        self.assertTrue(jack_to_two.beats(ten_to_ace))
        with self.assertRaises(GameError):
            classify_big_two(cards("AC 2D 3H 4S 5C"))

    def test_first_play_must_contain_club_three(self) -> None:
        game = make_big_two()
        with self.assertRaisesRegex(GameError, "♣3"):
            game.play(1, ["5C"])
        game.play(1, ["3C"])
        self.assertEqual(game.current_player_id, 2)

    def test_passes_reset_trick_to_last_player(self) -> None:
        game = make_big_two()
        game.play(1, ["3C"])
        game.pass_turn(2)
        game.pass_turn(3)
        self.assertEqual(game.current_player_id, 1)
        self.assertIsNone(game.current_combo)
        self.assertEqual(game.current_cards, [])

    def test_player_wins_when_hand_is_empty(self) -> None:
        game = make_big_two()
        game.hands[1] = cards("3C")
        game.play(1, ["3C"])
        self.assertIs(game.phase, Phase.FINISHED)
        self.assertEqual(game.winner_id, 1)

    def test_extra_card_goes_to_club_three_holder(self) -> None:
        class NoShuffle:
            @staticmethod
            def shuffle(items) -> None:
                return None

        game = BigTwoGame(1, rng=NoShuffle())
        for user_id in range(1, 4):
            game.join(user_id, f"玩家{user_id}")
        game.start(1)

        starter_id = next(
            user_id for user_id, hand in game.hands.items() if Card(3, "C") in hand
        )
        self.assertEqual(game.players[0].user_id, starter_id)
        self.assertEqual(game.current_player_id, starter_id)
        self.assertEqual(len(game.hands[starter_id]), 18)
        self.assertEqual(sorted(len(hand) for hand in game.hands.values()), [17, 17, 18])

    def test_two_joker_extras_follow_initial_lowest_card_order(self) -> None:
        class NoShuffle:
            @staticmethod
            def shuffle(items) -> None:
                return None

        game = BigTwoGame(1, include_jokers=True, rng=NoShuffle())
        for user_id in range(1, 5):
            game.join(user_id, f"玩家{user_id}")
        game.start(1)

        self.assertEqual([len(game.hands[user_id]) for user_id in range(1, 5)], [14, 14, 13, 13])
        self.assertIn(Card(15, "X"), game.hands[1])
        self.assertIn(Card(16, "X"), game.hands[2])

    def test_jokers_are_high_singles_or_a_pair(self) -> None:
        self.assertTrue(classify_big_two(cards("15X")).beats(classify_big_two(cards("2S"))))
        joker_pair = classify_big_two(cards("15X 16X"))
        self.assertEqual(joker_pair.category_name, "一對鬼牌")
        self.assertTrue(joker_pair.beats(classify_big_two(cards("2H 2S"))))
        with self.assertRaisesRegex(GameError, "鬼牌"):
            classify_big_two(cards("3C 4D 5H 6S 15X"))

    def test_triples_can_be_disabled_without_disabling_full_houses(self) -> None:
        game = make_big_two()
        game.allow_triples = False
        game.hands[1] = cards("3C 3D 3H 4C 4D 5C")

        with self.assertRaisesRegex(GameError, "未啟用三條"):
            game.play(1, ["3C", "3D", "3H"])

        game.play(1, ["3C", "3D", "3H", "4C", "4D"])
        self.assertEqual(game.current_combo.category_name, "葫蘆")


class OldMaidRulesTest(unittest.TestCase):
    def test_discards_initial_pairs(self) -> None:
        game = OldMaidGame(1)
        game.players = [Player(1, "甲"), Player(2, "乙")]
        game.hands = {1: cards("3C 3D 3H 3S 4C"), 2: []}
        self.assertEqual(game._discard_all_pairs(1), 2)
        self.assertEqual(game.hands[1], cards("4C"))

    def test_draw_makes_pair_and_advances(self) -> None:
        game = OldMaidGame(1, rng=random.Random(2))
        game.players = [Player(1, "甲"), Player(2, "乙"), Player(3, "丙")]
        game.hands = {1: cards("7C 9C"), 2: cards("7D 10C"), 3: cards("QH")}
        game.phase = Phase.PLAYING
        game.turn_index = 0
        game.turn_token = 5
        drawn, made_pair = game.draw(1, 2, 0, 5)
        self.assertEqual(drawn, Card(7, "D"))
        self.assertTrue(made_pair)
        self.assertTrue(all(card.rank != 7 for card in game.hands[1]))
        self.assertEqual(game.current_player_id, 2)
        self.assertIn("丟棄一對牌", game.log[-1])
        self.assertNotIn("7", game.log[-1])

    def test_rejects_stale_picker(self) -> None:
        game = OldMaidGame(1)
        game.players = [Player(1, "甲"), Player(2, "乙")]
        game.hands = {1: cards("3C"), 2: cards("QD")}
        game.phase = Phase.PLAYING
        game.turn_index = 0
        game.turn_token = 8
        with self.assertRaisesRegex(GameError, "失效"):
            game.draw(1, 2, 0, 7)

    def test_picker_shuffles_every_time_and_invalidates_older_menu(self) -> None:
        class ReverseShuffle:
            calls = 0

            @classmethod
            def shuffle(cls, items) -> None:
                cls.calls += 1
                items.reverse()

        game = OldMaidGame(1, rng=ReverseShuffle())
        game.players = [Player(1, "甲"), Player(2, "乙")]
        game.hands = {1: cards("3C"), 2: cards("4C 5D")}
        game.phase = Phase.PLAYING
        game.turn_index = 0
        game.turn_token = 4
        target_id, count, token = game.prepare_draw(1)
        self.assertEqual((target_id, count, token), (2, 2, 5))
        self.assertEqual(game.hands[2], cards("5D 4C"))
        self.assertEqual(ReverseShuffle.calls, 1)
        with self.assertRaisesRegex(GameError, "失效"):
            game.draw(1, 2, 0, 4)

    def test_joker_holder_is_immediately_marked_loser(self) -> None:
        game = OldMaidGame(1)
        game.players = [Player(1, "甲"), Player(2, "乙")]
        game.hands = {1: [Card(17, "X")], 2: []}
        game.phase = Phase.PLAYING
        self.assertTrue(game.finish_if_complete())
        self.assertIs(game.phase, Phase.FINISHED)
        self.assertEqual(game.loser_id, 1)

    def test_complete_games_always_end_with_one_loser(self) -> None:
        for seed in range(50):
            game = OldMaidGame(1, rng=random.Random(seed))
            for user_id in range(1, 6):
                game.join(user_id, f"玩家{user_id}")
            game.start(1)
            actions = 0
            while game.phase is Phase.PLAYING:
                game.draw(
                    game.current_player_id,
                    game.target_player_id,
                    0,
                    game.turn_token,
                )
                actions += 1
                self.assertLess(actions, 500)
            self.assertIsNotNone(game.loser_id)
            self.assertEqual(len(game.hands[game.loser_id]), 1)
            self.assertEqual(game.hands[game.loser_id][0], Card(17, "X"))


class CheatRulesTest(unittest.TestCase):
    def make_game(self, mode: str = "same") -> CheatGame:
        game = CheatGame(1, mode=mode, rng=random.Random(1))
        game.players = [Player(1, "甲"), Player(2, "乙"), Player(3, "丙")]
        game.hands = {
            1: cards("3C 4C"),
            2: cards("3D 5D"),
            3: cards("6H 7H"),
        }
        game.phase = Phase.PLAYING
        game.turn_index = 0
        game.claim_rank = None if mode == "same" else 14
        return game

    def test_same_rank_mode_keeps_claim_until_new_round(self) -> None:
        game = self.make_game()
        game.play(1, ["3C"], claim_rank=3)
        self.assertEqual(game.claim_rank, 3)
        game.continue_without_challenge(2)
        game.play(2, ["5D"])
        self.assertEqual(game.claim_rank, 3)

    def test_challenge_catches_lie_and_claimant_takes_pile(self) -> None:
        game = self.make_game()
        game.play(1, ["4C"], claim_rank=3)
        _, truthful, revealed = game.challenge(2)
        self.assertFalse(truthful)
        self.assertEqual(revealed, cards("4C"))
        self.assertIn(Card(4, "C"), game.hands[1])
        self.assertEqual(game.current_player_id, 2)

    def test_truthful_final_play_wins_after_no_challenge(self) -> None:
        game = self.make_game("sequence")
        game.hands[1] = cards("AC")
        game.play(1, ["14C"])
        game.continue_without_challenge(2)
        self.assertIs(game.phase, Phase.FINISHED)
        self.assertEqual(game.winner_id, 1)

    def test_sequence_advances_from_ace_to_two(self) -> None:
        game = self.make_game("sequence")
        game.play(1, ["3C"])
        game.continue_without_challenge(2)
        self.assertEqual(game.claim_rank, 2)


class NinetyNineRulesTest(unittest.TestCase):
    def make_game(self, *, party: bool = False) -> NinetyNineGame:
        game = NinetyNineGame(1, party_mode=party, rng=random.Random(1))
        game.players = [Player(1, "甲"), Player(2, "乙"), Player(3, "丙")]
        game.hands = {1: [], 2: [Card(2, "C")], 3: [Card(3, "C")]}
        game.phase = Phase.PLAYING
        game.total = 50
        game.turn_index = 0
        game.draw_pile = [Card(6, "C"), Card(8, "D"), Card(9, "H")]
        return game

    def test_standard_card_effects(self) -> None:
        game = self.make_game()
        game.hands[1] = [Card(10, "H")]
        game.play(1, "10H", "minus")
        self.assertEqual(game.total, 40)

        game.turn_index = 0
        game.hands[1] = [Card(12, "S")]
        game.play(1, "12S", "plus")
        self.assertEqual(game.total, 60)

    def test_spade_ace_and_jokers_reset_to_zero(self) -> None:
        game = self.make_game()
        game.hands[1] = [Card(14, "S")]
        game.play(1, "14S", "zero")
        self.assertEqual(game.total, 0)

        game.turn_index = 0
        game.hands[1] = [Card(15, "X")]
        game.play(1, "15X", "zero")
        self.assertEqual(game.total, 0)

    def test_four_reverses_and_five_chooses_next_player(self) -> None:
        game = self.make_game()
        game.hands[1] = [Card(4, "C")]
        game.play(1, "4C", "reverse")
        self.assertEqual(game.current_player_id, 3)

        game.turn_index = 0
        game.direction = 1
        game.hands[1] = [Card(5, "D")]
        game.play(1, "5D", "choose", target_id=3)
        self.assertEqual(game.current_player_id, 3)

    def test_party_seven_swaps_complete_hands(self) -> None:
        game = self.make_game(party=True)
        game.hands[1] = [Card(7, "C"), Card(8, "C")]
        game.hands[2] = [Card(2, "D")]
        game.draw_pile = [Card(6, "S")]
        game.play(1, "7C", "swap", target_id=2)
        self.assertEqual(game.hands[1], [Card(2, "D")])
        self.assertCountEqual(game.hands[2], [Card(8, "C"), Card(6, "S")])

    def test_party_non_spade_ace_rotates_hands_counterclockwise(self) -> None:
        game = self.make_game(party=True)
        game.hands = {
            1: [Card(14, "H")],
            2: [Card(2, "D")],
            3: [Card(3, "S")],
        }
        game.draw_pile = [Card(6, "S")]
        game.play(1, "14H", "rotate")
        self.assertEqual(game.hands[1], [Card(2, "D")])
        self.assertEqual(game.hands[2], [Card(3, "S")])
        self.assertCountEqual(game.hands[3], [Card(6, "S")])

    def test_stuck_player_is_eliminated_and_hand_discarded(self) -> None:
        game = self.make_game()
        game.total = 99
        game.hands[1] = [Card(2, "C"), Card(3, "D")]
        game.hands[2] = [Card(11, "C")]
        game.hands[3] = [Card(13, "C")]
        game._eliminate_stuck_players()
        self.assertIn(1, game.eliminated_ids)
        self.assertEqual(game.hands[1], [])
        self.assertCountEqual(game.discard_pile, [Card(2, "C"), Card(3, "D")])


if __name__ == "__main__":
    unittest.main()
