import unittest

from app.card_catalog import (
    ALL_CARD_DEFINITIONS,
    NUMBER_CARDS,
    FUNCTION_CARDS,
    OFFICIAL_FUNCTION_COPIES,
    GAME_RULES,
    CardDeck,
    build_deck,
    get_catalog,
)


class CardCatalogTests(unittest.TestCase):
    def test_number_cards_cover_four_colors_and_values_one_to_six(self):
        self.assertEqual(len(NUMBER_CARDS), 24)
        combos = {(card.color.value, card.value) for card in NUMBER_CARDS}
        self.assertEqual(len(combos), 24)
        self.assertEqual({value for _, value in combos}, {1, 2, 3, 4, 5, 6})

    def test_function_catalog_has_all_twelve_manual_cards(self):
        names = {card.name for card in FUNCTION_CARDS}
        self.assertEqual(len(FUNCTION_CARDS), 12)
        self.assertEqual(names, {
            "跳过喵", "冰冻喵", "否决喵", "发财喵", "贪心喵", "过河拆喵",
            "顺手牵喵", "变色喵", "破产喵", "变小喵", "拆迁喵", "兴奋喵",
        })

    def test_function_card_official_copy_counts_match_manual(self):
        expected = {
            "FUN_SKIP": 2,
            "FUN_FREEZE": 2,
            "FUN_VETO": 5,
            "FUN_WEALTH": 2,
            "FUN_GREED": 2,
            "FUN_RIVER": 2,
            "FUN_STEAL": 2,
            "FUN_COLOR_SHIFT": 2,
            "FUN_BANKRUPT": 2,
            "FUN_SHRINK": 2,
            "FUN_DEMOLISH": 2,
            "FUN_EXCITE": 2,
        }
        self.assertEqual(OFFICIAL_FUNCTION_COPIES, expected)
        self.assertEqual(sum(expected.values()), 27)

    def test_deck_builds_unique_physical_ids_and_official_function_total(self):
        deck = build_deck(shuffle=False)
        self.assertEqual(len(deck), 51)  # 24 数字开发占位 + 27 功能牌
        ids = [card.instance_id for card in deck]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sum(card.kind.value == "function" for card in deck), 27)

    def test_custom_copy_counts(self):
        deck = build_deck({"NUM_RED_1": 3, "FUN_VETO": 2}, shuffle=False)
        self.assertEqual(len(deck), 5)

    def test_deck_draw_and_hand_limit_burn(self):
        deck = CardDeck(build_deck(shuffle=False), seed=1)
        first = deck.draw(2)
        self.assertEqual(len(first), 2)
        self.assertEqual(deck.remaining, 49)

        result = deck.draw_to_hand(current_hand_count=9, count=3, hand_limit=10)
        self.assertEqual(len(result["received"]), 1)
        self.assertEqual(len(result["burned"]), 2)
        self.assertEqual(result["hand_count_after"], 10)
        self.assertEqual(deck.remaining, 46)

    def test_shrink_card_targets_placed_cat_not_cup(self):
        shrink = next(card for card in FUNCTION_CARDS if card.name == "变小喵")
        self.assertEqual(shrink.effect_key, "reduce_opponent_placed_cat_to_one_point")
        self.assertEqual(shrink.target, "opponent_placed_cat")

    def test_game_rules_from_manual(self):
        self.assertEqual(GAME_RULES["initial_hand"]["first_player"], {
            "number_cards": 2, "function_cards": 1
        })
        self.assertEqual(GAME_RULES["initial_hand"]["second_player"], {
            "number_cards": 3, "function_cards": 1
        })
        self.assertEqual(GAME_RULES["hand_limit"], 10)
        self.assertEqual(GAME_RULES["win_condition"]["filled_cups"], 8)

    def test_catalog_marks_number_counts_as_unknown(self):
        catalog = get_catalog()
        self.assertTrue(catalog["official_function_card_counts_verified"])
        self.assertFalse(catalog["official_number_card_counts_verified"])
        self.assertEqual(catalog["official_function_card_total"], 27)
        self.assertEqual(catalog["function_card_type_count"], 12)


if __name__ == "__main__":
    unittest.main()
