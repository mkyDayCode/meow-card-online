"""原版规则修正的自动化测试（开局发牌 / 3×3 棋盘 / 回合状态机）。

用法：
    python test_original_rules.py
    python -m unittest test_original_rules -v

说明：
- 只断言已确认的原版规则；未确认的杯位位置仅检查“可配置且有 8 个有效位”。
- 不使用网络或 WebSocket，直接驱动 GameState。
"""
import unittest
from collections import Counter

from app.card_catalog import CardKind, build_deck
from app.effect_engine import (
    CUP_COUNT,
    CUP_GRID_SLOTS,
    GRID_CENTER_SLOT,
    GRID_SIZE,
    CupState,
    GameRuleError,
    GameState,
)


def card(code):
    return build_deck({code: 1}, shuffle=False)[0]


def fresh_game():
    """干净状态：清空手牌与牌堆，保留默认 8 杯棋盘，先手 p1、功能牌阶段。"""
    game = GameState.new_game("p1", "玩家一", "p2", "玩家二", seed=123)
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


def count_kind(game, player_id, kind):
    return sum(item.kind == kind for item in game.players[player_id].hand)


class InitialDealTests(unittest.TestCase):
    def test_first_player_has_one_function_and_two_number_cards(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        self.assertEqual(count_kind(game, "a", CardKind.FUNCTION), 1)
        self.assertEqual(count_kind(game, "a", CardKind.NUMBER), 2)
        self.assertEqual(len(game.players["a"].hand), 3)

    def test_second_player_has_one_function_and_three_number_cards(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        self.assertEqual(count_kind(game, "b", CardKind.FUNCTION), 1)
        self.assertEqual(count_kind(game, "b", CardKind.NUMBER), 3)
        self.assertEqual(len(game.players["b"].hand), 4)

    def test_initial_deal_deducts_both_decks(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        self.assertEqual(len(game.number_deck), 24 - 5)
        self.assertEqual(len(game.function_deck), 27 - 2)
        number_total = (
            count_kind(game, "a", CardKind.NUMBER)
            + count_kind(game, "b", CardKind.NUMBER)
            + len(game.number_deck)
            + sum(item.kind == CardKind.NUMBER for item in game.burned_cards)
        )
        self.assertEqual(number_total, 24)

    def test_initial_deal_raises_when_number_deck_is_short(self):
        with self.assertRaises(GameRuleError):
            GameState.new_game(
                "a", "先手", "b", "后手",
                copies_by_code={"NUM_RED_1": 1, "FUN_SKIP": 2},
            )

    def test_initial_deal_raises_when_function_deck_is_short(self):
        with self.assertRaises(GameRuleError):
            GameState.new_game(
                "a", "先手", "b", "后手",
                copies_by_code={"NUM_RED_1": 5, "FUN_SKIP": 1},
            )

    def test_hands_of_both_players_are_isolated(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        first_ids = {item.instance_id for item in game.players["a"].hand}
        second_ids = {item.instance_id for item in game.players["b"].hand}
        self.assertFalse(first_ids & second_ids)
        removed = game.players["a"].hand.pop()
        self.assertNotIn(removed.instance_id, {c.instance_id for c in game.players["b"].hand})


class BoardTests(unittest.TestCase):
    def test_server_keeps_only_eight_valid_cups(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        self.assertEqual(CUP_COUNT, 8)
        self.assertEqual(len(game.cups), 8)
        self.assertEqual([cup.index for cup in game.cups], list(range(8)))

    def test_board_is_three_by_three_with_center_deal_area(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        public = game.public_state()
        self.assertEqual(GRID_SIZE, 3)
        self.assertEqual(GRID_CENTER_SLOT, 4)
        self.assertEqual(public["board"]["grid_size"], 3)
        self.assertEqual(public["board"]["center_slot"], 4)
        self.assertEqual(public["board"]["center_role"], "deal_area")
        slots = public["board"]["cup_slots"]
        self.assertEqual(len(slots), 8)
        self.assertEqual(len(set(slots)), 8)
        self.assertNotIn(public["board"]["center_slot"], slots)
        self.assertEqual([cup["slot"] for cup in public["cups"]], list(CUP_GRID_SLOTS))

    def test_default_board_has_four_colored_and_four_white_cups(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        counts = Counter(cup.color for cup in game.cups)
        self.assertEqual(counts["red"], 1)
        self.assertEqual(counts["blue"], 1)
        self.assertEqual(counts["green"], 1)
        self.assertEqual(counts["yellow"], 1)
        self.assertEqual(counts["normal"], 4)
        self.assertEqual(sum(counts.values()), 8)

    def test_center_deal_area_cannot_hold_cards(self):
        game = fresh_game()
        number = give(game, "p1", "NUM_RED_1")[0]
        game.phase = "number"
        self.assertNotIn(GRID_CENTER_SLOT, CUP_GRID_SLOTS)
        # 服务端只接受 0～7 的杯位索引，中央槽位（第 9 格）无法作为目标。
        with self.assertRaises(GameRuleError):
            game.play_number_card("p1", number.instance_id, CUP_COUNT)
        self.assertIn(number, game.players["p1"].hand)

    def test_center_deal_area_is_not_scored(self):
        game = fresh_game()
        own = card("NUM_RED_6")
        game.cups[0] = CupState(index=0, color="red", placed_by="p1", placed_card=own)
        scores = game.calculate_scores()
        self.assertEqual(scores, {"p1": 12, "p2": 0})  # 红色格 + 红 6 = 12 分，仅 8 个杯位参与
        self.assertEqual(len(game.cups), 8)

    def test_function_cards_cannot_target_center_slot(self):
        game = fresh_game()
        game.cups[0] = CupState(index=0, color="red", placed_by="p2", placed_card=card("NUM_BLUE_2"))
        color_shift = give(game, "p1", "FUN_COLOR_SHIFT")[0]
        with self.assertRaises(GameRuleError):
            game.play_function(
                "p1", color_shift.instance_id,
                params={"cup_index": CUP_COUNT},
            )
        shrink = give(game, "p1", "FUN_SHRINK")[0]
        with self.assertRaises(GameRuleError):
            game.play_function("p1", shrink.instance_id, params={"cup_index": CUP_COUNT})
        demolish = give(game, "p1", "FUN_DEMOLISH")[0]
        with self.assertRaises(GameRuleError):
            game.play_function("p1", demolish.instance_id, params={"cup_index": CUP_COUNT})

    def test_both_players_see_the_same_board(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        self.assertEqual(
            game.private_state("a")["cups"],
            game.private_state("b")["cups"],
        )


class TurnFlowTests(unittest.TestCase):
    def test_first_turn_starts_in_function_phase(self):
        game = GameState.new_game(
            "a", "先手", "b", "后手",
            seed=3,
            copies_by_code={"NUM_RED_1": 5, "FUN_SKIP": 2},
        )
        self.assertEqual(game.turn_number, 1)
        self.assertEqual(game.current_player_id, "a")
        self.assertEqual(game.phase, "function")

    def test_first_player_can_play_function_card_on_first_turn(self):
        game = GameState.new_game(
            "a", "先手", "b", "后手",
            seed=3,
            copies_by_code={"NUM_RED_1": 5, "FUN_SKIP": 2},
        )
        skip = next(c for c in game.players["a"].hand if c.kind == CardKind.FUNCTION)
        result = game.play_function("a", skip.instance_id)
        self.assertEqual(result["status"], "resolved")
        self.assertTrue(game.players["b"].skip_number_phase_next)

    def test_first_player_can_end_function_phase(self):
        game = fresh_game()
        give(game, "p1", "FUN_SKIP")
        result = game.end_function_phase("p1")
        self.assertEqual(result["status"], "phase_changed")
        self.assertEqual(game.phase, "number")

    def test_first_player_can_play_number_card(self):
        game = fresh_game()
        number = give(game, "p1", "NUM_RED_3")[0]
        game.end_function_phase("p1")
        result = game.play_number_card("p1", number.instance_id, 0)
        self.assertEqual(result["status"], "turn_ended")
        self.assertEqual(game.cups[0].placed_by, "p1")
        self.assertEqual(game.current_player_id, "p2")

    def test_first_player_can_draw_number_card_to_end_turn(self):
        game = fresh_game()
        game.phase = "number"
        game.number_deck = [card("NUM_BLUE_4")]
        result = game.draw_number_card("p1")
        self.assertEqual(result["status"], "turn_ended")
        self.assertEqual(result["received"], 1)
        self.assertEqual(game.current_player_id, "p2")

    def test_second_player_enters_function_phase(self):
        game = fresh_game()
        give(game, "p2", "FUN_SKIP")
        number = give(game, "p1", "NUM_GREEN_2")[0]
        game.end_function_phase("p1")
        game.play_number_card("p1", number.instance_id, 0)
        self.assertEqual(game.current_player_id, "p2")
        self.assertEqual(game.phase, "function")

    def test_number_play_records_next_turn_notice(self):
        game = fresh_game()
        game.turn_notices.clear()
        number = give(game, "p1", "NUM_RED_3")[0]
        game.phase = "number"
        game.play_number_card("p1", number.instance_id, 0)
        self.assertIn("轮到 玩家二（第 2 回合）", game.turn_notices)

    def test_fully_skipped_turn_records_notice(self):
        game = fresh_game()
        game.turn_notices.clear()
        game.players["p2"].skip_function_phase_next = True
        game.players["p2"].skip_number_phase_next = True
        number = give(game, "p1", "NUM_RED_3")[0]
        game.phase = "number"
        game.play_number_card("p1", number.instance_id, 0)
        self.assertEqual(game.current_player_id, "p1")
        self.assertEqual(game.turn_number, 3)
        notices = " | ".join(game.turn_notices)
        self.assertIn(
            "轮到 玩家二（第 2 回合），但功能牌阶段和数字牌阶段均被跳过", notices
        )
        self.assertIn("轮到 玩家一（第 3 回合）", notices)

    def test_auto_end_function_phase_records_notice(self):
        game = fresh_game()
        give(game, "p1", "FUN_VETO")
        game.turn_notices.clear()
        self.assertTrue(game._maybe_auto_end_function_phase("p1"))
        self.assertEqual(game.phase, "number")
        self.assertIn(
            "玩家一 没有可主动打出的功能牌，自动进入数字牌阶段", game.turn_notices
        )

    def test_auto_end_with_skipped_number_phase_records_notice(self):
        game = fresh_game()
        give(game, "p1", "FUN_VETO")
        game.skip_number_this_turn = True
        game.turn_notices.clear()
        self.assertTrue(game._maybe_auto_end_function_phase("p1"))
        self.assertEqual(game.current_player_id, "p2")
        self.assertIn(
            "玩家一 没有可主动打出的功能牌，且数字牌阶段被跳过，回合结束",
            game.turn_notices,
        )

    def test_turn_switch_resets_turn_scoped_state(self):
        game = fresh_game()
        game.phase = "number"
        game.number_deck = [card("NUM_YELLOW_5")]
        game.pending_action = None
        game.pending_choice = None
        game.draw_number_card("p1")
        self.assertEqual(game.current_player_id, "p2")
        self.assertEqual(game.turn_number, 2)
        self.assertEqual(game.number_plays_remaining, 1)
        self.assertIsNone(game.pending_action)
        self.assertIsNone(game.pending_choice)

    def test_veto_cancels_function_and_actor_keeps_function_phase(self):
        game = fresh_game()
        skip = give(game, "p1", "FUN_SKIP")[0]
        wealth = give(game, "p1", "FUN_WEALTH")[0]
        veto = give(game, "p2", "FUN_VETO")[0]
        game.number_deck = [card("NUM_RED_1"), card("NUM_BLUE_1")]

        opened = game.play_function("p1", skip.instance_id)
        self.assertEqual(opened["status"], "awaiting_veto")
        cancelled = game.respond_veto("p2", veto.instance_id)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertFalse(game.players["p2"].skip_number_phase_next)
        self.assertEqual(game.current_player_id, "p1")
        self.assertEqual(game.phase, "function")

        # 否决后先手仍可继续自己的功能牌阶段。
        continued = game.play_function("p1", wealth.instance_id)
        self.assertEqual(continued["status"], "resolved")
        self.assertEqual(continued["received"], 2)

    def test_pending_discard_choice_blocks_other_actions(self):
        game = fresh_game()
        greed = give(game, "p1", "FUN_GREED")[0]
        give(game, "p1", "NUM_RED_1")
        game.function_deck = [card("FUN_FREEZE"), card("FUN_SKIP")]
        result = game.play_function("p1", greed.instance_id)
        self.assertEqual(result["pending_choice"], "discard_own_one")
        self.assertIsNotNone(game.pending_choice)

        with self.assertRaises(GameRuleError):
            game.end_function_phase("p1")
        with self.assertRaises(GameRuleError):
            game.draw_number_card("p1")

        chosen = game.pending_choice.eligible_card_ids[0]
        completed = game.choose_discard("p1", chosen)
        self.assertEqual(completed["status"], "choice_completed")
        self.assertIsNone(game.pending_choice)


class TurnStartFunctionGrantTests(unittest.TestCase):
    """已确认：每回合开始补 1 张功能牌，但双方各自的第一个回合不补。"""

    def test_first_turn_of_each_player_does_not_grant(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        self.assertEqual(len(game.function_deck), 27 - 2)
        self.assertEqual(count_kind(game, "a", CardKind.FUNCTION), 1)

        game.phase = "number"
        game.draw_number_card("a")
        self.assertEqual(game.current_player_id, "b")
        self.assertEqual(game.players["b"].turns_started, 1)
        self.assertEqual(count_kind(game, "b", CardKind.FUNCTION), 1)
        self.assertEqual(len(game.function_deck), 27 - 2)

    def test_first_player_second_turn_grants_one_function_card(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        game.phase = "number"
        game.draw_number_card("a")
        game.phase = "number"
        game.draw_number_card("b")

        self.assertEqual(game.current_player_id, "a")
        self.assertEqual(game.players["a"].turns_started, 2)
        self.assertEqual(count_kind(game, "a", CardKind.FUNCTION), 2)
        self.assertEqual(len(game.function_deck), 27 - 3)

    def test_second_player_second_turn_grants_one_function_card(self):
        game = GameState.new_game("a", "先手", "b", "后手", seed=11)
        for _ in range(3):
            game.phase = "number"
            game.draw_number_card(game.current_player_id)

        self.assertEqual(game.current_player_id, "b")
        self.assertEqual(game.players["b"].turns_started, 2)
        self.assertEqual(count_kind(game, "b", CardKind.FUNCTION), 2)
        self.assertEqual(len(game.function_deck), 27 - 4)

    def test_turn_start_grant_burns_when_hand_is_full(self):
        game = fresh_game()
        game.players["p2"].turns_started = 1
        game.players["p2"].hand.extend(card("NUM_RED_1") for _ in range(10))
        game.function_deck = [card("FUN_SKIP")]
        game.phase = "number"
        game.draw_number_card("p1")

        self.assertEqual(game.current_player_id, "p2")
        self.assertEqual(len(game.players["p2"].hand), 10)
        self.assertEqual(len(game.function_deck), 0)
        self.assertEqual(len(game.burned_cards), 1)


if __name__ == "__main__":
    unittest.main()
