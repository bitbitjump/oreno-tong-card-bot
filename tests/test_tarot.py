import random
import unittest

from card_party_bot.tarot import TAROT_CARDS, TAROT_SPREADS, TarotSession


class TarotDataTest(unittest.TestCase):
    def test_standard_rws_deck_has_78_unique_cards(self) -> None:
        self.assertEqual(len(TAROT_CARDS), 78)
        self.assertEqual(len({card.id for card in TAROT_CARDS}), 78)
        self.assertEqual(sum(card.arcana == "major" for card in TAROT_CARDS), 22)
        self.assertEqual(sum(card.arcana == "minor" for card in TAROT_CARDS), 56)
        for card in TAROT_CARDS:
            self.assertGreaterEqual(len(card.upright), 4)
            self.assertGreaterEqual(len(card.reversed), 4)

    def test_spread_position_counts(self) -> None:
        self.assertEqual(len(TAROT_SPREADS["daily"].positions), 1)
        self.assertEqual(len(TAROT_SPREADS["three"].positions), 3)
        self.assertEqual(len(TAROT_SPREADS["relationship"].positions), 6)
        self.assertEqual(len(TAROT_SPREADS["celtic"].positions), 10)

    def test_session_draws_without_replacement_and_completes(self) -> None:
        session = TarotSession(
            1, TAROT_SPREADS["three"], "測試", True, False, random.Random(1)
        )
        session.begin()
        for _ in range(3):
            session.draw()
        self.assertTrue(session.completed)
        self.assertEqual(len({item.card.id for item in session.drawn}), 3)

    def test_major_only_uses_22_cards(self) -> None:
        session = TarotSession(
            1, TAROT_SPREADS["celtic"], None, False, True, random.Random(1)
        )
        self.assertEqual(len(session.deck), 22)
        session.begin()
        drawn = session.draw()
        self.assertEqual(drawn.card.arcana, "major")
        self.assertFalse(drawn.reversed)


if __name__ == "__main__":
    unittest.main()
