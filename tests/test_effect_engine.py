import unittest

from app.card_catalog import CardKind, build_deck
from app.effect_engine import (
    CUP_COUNT,
    GameRuleError,
    GameState,
    CupState,
)


def card(code):
    return build_deck({code: 1}, shuffle=False)[0]


def fresh_game(cup_colors=None):
    game = GameState.new_game(
        "p1", "玩家一", "p2", "玩家二",
        seed=123,
        cup_colors=cup_colors or ["normal"] * CUP_COUNT,
    )
    game.players["p1"].hand.clear()
    game.players["p2"].hand.clear()
    game.number_deck = []
    game.function_deck = []
    game.discard_pile.clear()
    game.burned_cards.clear()
    game.function_history.clear()
    game.current_player_id = "p1"
    game.phase = "function"
    game.number_plays_remaining = 1
    game.skip_number_this_turn = False
    game.skip_function_this_turn = False
    game.pending_action = None
    game.pending_choice = None
    game.game_over = False
    game.winner_id = None
    game.turn_number = 1
    return game


def give(game, player_id, *codes):
    cards = [card(code) for code in codes]
    game.players[player_id].hand.extend(cards)
    return cards


class EffectEngineTests(unittest.TestCase):
    def test_initial_deal_matches_confirmed_rules(self):
        game = GameState.new_game("a", "A", "b", "B", seed=5)
        self.assertEqual(
            sum(c.kind == CardKind.NUMBER for c in game.players["a"].hand), 2
        )
        # 已确认：先手开局 1 张功能牌 + 2 张数字牌，回合开始不再额外补牌。
        self.assertEqual(
            sum(c.kind == CardKind.FUNCTION for c in game.players["a"].hand), 1
        )
        self.assertEqual(len(game.players["a"].hand), 3)
        self.assertEqual(
            sum(c.kind == CardKind.NUMBER for c in game.players["b"].hand), 3
        )
        self.assertEqual(
            sum(c.kind == CardKind.FUNCTION for c in game.players["b"].hand), 1
        )
        self.assertEqual(len(game.players["b"].hand), 4)
        self.assertEqual(len(game.number_deck), 24 - 5)
        self.assertEqual(len(game.function_deck), 27 - 2)

    def test_skip_cat_skips_opponents_next_number_phase(self):
        game = fresh_game()
        skip = give(game, "p1", "FUN_SKIP")[0]
        result = game.play_function("p1", skip.instance_id)
        self.assertEqual(result["status"], "resolved")
        self.assertTrue(game.players["p2"].skip_number_phase_next)

        if game.phase == "function":
            game.end_function_phase("p1")
        number = card("NUM_RED_1")
        game.players["p1"].hand.append(number)
        game.play_number_card("p1", number.instance_id, 0)
        # 玩家二没有可主动打出的功能牌，功能阶段自动结束；数字阶段也被跳过。
        self.assertEqual(game.current_player_id, "p1")
        self.assertFalse(game.players["p2"].skip_number_phase_next)

    def test_freeze_cat_skips_opponents_next_function_phase(self):
        game = fresh_game()
        freeze = give(game, "p1", "FUN_FREEZE")[0]
        game.play_function("p1", freeze.instance_id)
        self.assertTrue(game.players["p2"].skip_function_phase_next)

        if game.phase == "function":
            game.end_function_phase("p1")
        number = card("NUM_RED_1")
        game.players["p1"].hand.append(number)
        game.play_number_card("p1", number.instance_id, 0)
        self.assertEqual(game.current_player_id, "p2")
        self.assertEqual(game.phase, "number")
        self.assertFalse(game.players["p2"].skip_function_phase_next)

    def test_veto_cancels_function_card(self):
        game = fresh_game()
        skip = give(game, "p1", "FUN_SKIP")[0]
        veto = give(game, "p2", "FUN_VETO")[0]
        result = game.play_function("p1", skip.instance_id)
        self.assertEqual(result["status"], "awaiting_veto")
        self.assertIsNotNone(game.pending_action)

        cancelled = game.respond_veto("p2", veto.instance_id)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertFalse(game.players["p2"].skip_number_phase_next)
        self.assertIsNone(game.pending_action)
        self.assertEqual(len(game.function_history), 2)

    def test_veto_window_can_be_passed(self):
        game = fresh_game()
        skip = give(game, "p1", "FUN_SKIP")[0]
        give(game, "p2", "FUN_VETO")
        game.play_function("p1", skip.instance_id)
        result = game.pass_reaction("p2")
        self.assertEqual(result["status"], "resolved")
        self.assertTrue(game.players["p2"].skip_number_phase_next)

    def test_wealth_draws_two_number_cards(self):
        game = fresh_game()
        wealth = give(game, "p1", "FUN_WEALTH")[0]
        game.number_deck = [card("NUM_RED_1"), card("NUM_BLUE_2")]
        result = game.play_function("p1", wealth.instance_id)
        self.assertEqual(result["received"], 2)
        self.assertEqual(len(game.players["p1"].hand), 2)
        self.assertEqual(len(game.number_deck), 0)

    def test_wealth_respects_hand_limit_and_burns_overflow(self):
        game = fresh_game()
        wealth = give(game, "p1", "FUN_WEALTH")[0]
        fillers = [
            card("NUM_RED_1"), card("NUM_BLUE_2"), card("NUM_GREEN_3"),
            card("NUM_YELLOW_4"), card("NUM_RED_5"), card("NUM_BLUE_6"),
            card("NUM_GREEN_1"), card("NUM_YELLOW_2"), card("NUM_RED_3"),
        ]
        game.players["p1"].hand.extend(fillers)
        game.number_deck = [card("NUM_GREEN_4"), card("NUM_YELLOW_5")]
        result = game.play_function("p1", wealth.instance_id)
        self.assertEqual(result["received"], 1)
        self.assertEqual(result["burned"], 1)
        self.assertEqual(len(game.players["p1"].hand), 10)
        self.assertEqual(len(game.burned_cards), 1)
        self.assertEqual(len(game.discard_pile), 1)  # only the played Wealth card

    def test_greed_draws_two_functions_then_requires_own_discard(self):
        game = fresh_game()
        greed = give(game, "p1", "FUN_GREED")[0]
        keep = give(game, "p1", "NUM_RED_1")[0]
        new_functions = [card("FUN_SKIP"), card("FUN_FREEZE")]
        game.function_deck = new_functions[:]
        result = game.play_function("p1", greed.instance_id)
        self.assertEqual(result["pending_choice"], "discard_own_one")
        self.assertEqual(len(game.players["p1"].hand), 3)

        chosen = game.players["p1"].hand[0]
        completed = game.choose_discard("p1", chosen.instance_id)
        self.assertEqual(completed["status"], "choice_completed")
        self.assertIsNone(game.pending_choice)
        self.assertEqual(len(game.players["p1"].hand), 2)
        self.assertEqual(len(game.discard_pile), 2)  # Greed + chosen card

    def test_river_cat_reveals_up_to_three_opponent_cards_and_discards_one(self):
        game = fresh_game()
        river = give(game, "p1", "FUN_RIVER")[0]
        opponent_cards = give(game, "p2", "NUM_RED_1", "FUN_SKIP", "NUM_BLUE_2", "NUM_GREEN_3")
        result = game.play_function("p1", river.instance_id)
        self.assertEqual(result["pending_choice"], "discard_opponent_one")
        self.assertEqual(len(result["revealed_cards"]), 3)
        selected_id = result["revealed_cards"][0]["instance_id"]

        game.choose_discard("p1", selected_id)
        self.assertEqual(len(game.players["p2"].hand), 3)
        self.assertNotIn(selected_id, [c.instance_id for c in game.players["p2"].hand])

    def test_steal_cat_takes_random_card_from_recent_five_history(self):
        game = fresh_game()
        steal = give(game, "p1", "FUN_STEAL")[0]
        old = [card("FUN_SKIP"), card("FUN_FREEZE"), card("FUN_WEALTH")]
        game.function_history = [
            type("History", (), {"player_id": "p2", "card": c})() for c in old
        ]
        game.discard_pile.extend(old)
        result = game.play_function("p1", steal.instance_id)
        self.assertTrue(result["received"])
        self.assertEqual(len(game.players["p1"].hand), 1)
        self.assertEqual(len(game.function_history), 3)  # 2 张未被抽走的旧牌 + 当前顺手牵喵
        self.assertEqual(len(game.discard_pile), 3)  # 当前顺手牵喵 + 2 张未被抽走的旧牌

    def test_color_shift_randomly_changes_selected_grid_color(self):
        game = fresh_game(cup_colors=["red"] + ["normal"] * 7)
        color = give(game, "p1", "FUN_COLOR_SHIFT")[0]
        with self.assertRaisesRegex(GameRuleError, "系统随机选择"):
            game.play_function(
                "p1", color.instance_id, params={"cup_index": 0, "new_color": "blue"}
            )

        result = game.play_function("p1", color.instance_id, params={"cup_index": 0})
        self.assertEqual(result["old_color"], "red")
        self.assertIn(result["new_color"], {"red", "blue", "green", "yellow", "normal"})
        self.assertNotEqual(result["new_color"], "red")
        self.assertEqual(game.cups[0].color, result["new_color"])
        self.assertTrue(all(cup.color == "normal" for cup in game.cups[1:]))

    def test_bankrupt_discards_all_number_cards_from_both_hands(self):
        game = fresh_game()
        bankrupt = give(game, "p1", "FUN_BANKRUPT")[0]
        give(game, "p1", "NUM_RED_1", "FUN_SKIP")
        give(game, "p2", "NUM_BLUE_2", "NUM_GREEN_3", "FUN_FREEZE")
        result = game.play_function("p1", bankrupt.instance_id)
        self.assertEqual(result["discarded_total"], 3)
        self.assertEqual(result["discarded_by_player"], {"p1": 1, "p2": 2})
        self.assertEqual([c.name for c in game.players["p1"].hand], ["跳过喵"])
        self.assertEqual([c.name for c in game.players["p2"].hand], ["冰冻喵"])

    def test_shrink_cat_sets_opponents_placed_cat_to_one_point(self):
        game = fresh_game(cup_colors=["red"] + ["normal"] * 7)
        placed = card("NUM_RED_4")
        game.cups[0] = CupState(index=0, color="red", placed_by="p2", placed_card=placed)
        shrink = give(game, "p1", "FUN_SHRINK")[0]
        result = game.play_function(
            "p1", shrink.instance_id, params={"cup_index": 0}
        )
        self.assertEqual(result["score"], 1)
        self.assertEqual(game.cups[0].score_override, 1)
        self.assertEqual(game.cups[0].color, "red")
        self.assertEqual(game.calculate_scores()["p2"], 1)

    def test_demolish_cat_removes_opponents_placed_card(self):
        game = fresh_game()
        placed = card("NUM_BLUE_5")
        game.cups[2] = CupState(index=2, color="blue", placed_by="p2", placed_card=placed)
        demolish = give(game, "p1", "FUN_DEMOLISH")[0]
        result = game.play_function(
            "p1", demolish.instance_id, params={"cup_index": 2}
        )
        self.assertEqual(result["discarded_card"]["instance_id"], placed.instance_id)
        self.assertFalse(game.cups[2].occupied)
        self.assertIn(placed, game.discard_pile)

    def test_demolish_can_target_any_occupied_cup(self):
        game = fresh_game()
        own_placed = card("NUM_GREEN_3")
        game.cups[1] = CupState(index=1, color="green", placed_by="p1", placed_card=own_placed)
        demolish = give(game, "p1", "FUN_DEMOLISH")[0]
        result = game.play_function(
            "p1", demolish.instance_id, params={"cup_index": 1}
        )
        self.assertEqual(result["discarded_card"]["instance_id"], own_placed.instance_id)
        self.assertFalse(game.cups[1].occupied)

    def test_excite_allows_two_number_plays_in_one_turn(self):
        game = fresh_game()
        excite = give(game, "p1", "FUN_EXCITE")[0]
        first = give(game, "p1", "NUM_RED_1")[0]
        second = give(game, "p1", "NUM_BLUE_2")[0]
        game.play_function("p1", excite.instance_id)
        # 没有其他可打出的功能牌，功能阶段自动结束。
        self.assertEqual(game.phase, "number")
        first_result = game.play_number_card("p1", first.instance_id, 0)
        self.assertEqual(first_result["number_plays_remaining"], 1)
        self.assertEqual(game.current_player_id, "p1")
        second_result = game.play_number_card("p1", second.instance_id, 1)
        self.assertEqual(second_result["status"], "turn_ended")
        self.assertEqual(game.current_player_id, "p2")

    def test_draw_number_card_ends_number_phase(self):
        game = fresh_game()
        game.phase = "number"
        game.number_deck = [card("NUM_RED_1")]
        result = game.draw_number_card("p1")
        self.assertEqual(result["received"], 1)
        self.assertEqual(game.current_player_id, "p2")
        # 玩家二没有功能牌，回合开始时功能阶段自动结束，进入数字阶段。
        self.assertEqual(game.phase, "number")

    def test_private_state_does_not_reveal_opponent_hand(self):
        game = fresh_game()
        own = give(game, "p1", "NUM_RED_1")[0]
        give(game, "p2", "FUN_SKIP")
        private = game.private_state("p1")
        self.assertEqual(private["your_hand"][0]["instance_id"], own.instance_id)
        self.assertEqual(private["opponent_hand_count"], 1)
        self.assertNotIn("opponent_hand", private)

    def test_function_phase_auto_ends_when_only_veto_is_left(self):
        game = fresh_game()
        give(game, "p1", "FUN_VETO")
        game.play_function  # ensure engine method is present
        # 开局阶段没有待响应的对手功能牌；否决喵不能主动打出。
        game._maybe_auto_end_function_phase("p1")
        self.assertEqual(game.phase, "number")

    def test_river_cat_cannot_be_played_when_opponent_has_no_hand(self):
        game = fresh_game()
        river = give(game, "p1", "FUN_RIVER")[0]
        with self.assertRaises(GameRuleError):
            game.play_function("p1", river.instance_id)
        self.assertIn(river, game.players["p1"].hand)

    def test_steal_cat_cannot_be_played_without_function_history(self):
        game = fresh_game()
        steal = give(game, "p1", "FUN_STEAL")[0]
        with self.assertRaises(GameRuleError):
            game.play_function("p1", steal.instance_id)
        self.assertIn(steal, game.players["p1"].hand)

    def test_game_ends_when_eighth_cup_is_filled(self):
        game = fresh_game()
        for index in range(7):
            owner = "p1" if index % 2 == 0 else "p2"
            value_code = "NUM_RED_2" if owner == "p1" else "NUM_BLUE_1"
            game.cups[index] = CupState(
                index=index,
                color="normal",
                placed_by=owner,
                placed_card=card(value_code),
            )
        last = give(game, "p1", "NUM_RED_6")[0]
        game.phase = "number"
        result = game.play_number_card("p1", last.instance_id, 7)
        self.assertEqual(result["status"], "game_over")
        self.assertTrue(game.game_over)
        self.assertEqual(game.winner_id, "p1")
        self.assertEqual(game.phase, "finished")

    def test_rejects_number_card_in_function_phase(self):
        game = fresh_game()
        number = give(game, "p1", "NUM_RED_1")[0]
        with self.assertRaises(GameRuleError):
            game.play_function("p1", number.instance_id)


if __name__ == "__main__":
    unittest.main()
