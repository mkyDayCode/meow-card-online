import unittest

from app.card_catalog import build_deck
from app.effect_engine import GameRuleError
from app.main import Player, Room, process_game_action, rps_payload


SAFE_FUNCTION_EFFECTS = {
    "skip_opponent_number_phase",
    "skip_opponent_function_phase",
    "gain_two_number_cards",
    "gain_two_function_cards_then_discard_one",
    "inspect_random_three_opponent_cards_discard_one",
    "discard_all_number_cards_both_players",
    "play_two_number_cards_this_turn",
}


def playable_function_card(game, player_id):
    """返回一张无需额外参数即可打出的功能牌；必要时补一张测试牌保证稳定。"""
    for card in game.players[player_id].hand:
        if card.kind.value == "function" and card.effect_key in SAFE_FUNCTION_EFFECTS:
            return card
    extra = build_deck({"FUN_SKIP": 1}, shuffle=False)[0]
    game.players[player_id].hand.append(extra)
    return extra


def play_rps(room, host_choice="rock", guest_choice="scissors"):
    """按序提交双方出拳；默认房主获胜并取得先手。"""
    process_game_action(room, room.players[0], {"type": "rps_choice", "choice": host_choice})
    return process_game_action(
        room, room.players[1], {"type": "rps_choice", "choice": guest_choice}
    )


def start_game(room, host_choice="rock", guest_choice="scissors"):
    process_game_action(room, room.players[0], {"type": "start_game"})
    return play_rps(room, host_choice, guest_choice)


def hand_counts(game, player_id):
    hand = game.players[player_id].hand
    functions = sum(card.kind.value == "function" for card in hand)
    numbers = sum(card.kind.value == "number" for card in hand)
    return functions, numbers


class RoomGameIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.host = Player("host-id", "房主", "host-token", connected=True)
        self.guest = Player("guest-id", "好友", "guest-token", connected=True)
        self.room = Room("123456", players=[self.host, self.guest])

    def test_host_starts_rps_without_creating_game_or_dealing_cards(self):
        result = process_game_action(self.room, self.host, {"type": "start_game"})
        self.assertEqual(result["status"], "rps_started")
        self.assertIsNotNone(self.room.rps)
        self.assertIsNone(self.room.game)
        self.assertEqual(self.room.rps.choices, {})

    def test_choice_is_hidden_from_opponent_before_both_submit(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        process_game_action(self.room, self.host, {"type": "rps_choice", "choice": "rock"})

        guest_view = rps_payload(self.room, "guest-id")
        self.assertIsNone(guest_view["your_choice"])
        self.assertIsNone(guest_view["result"])
        self.assertTrue(guest_view["opponent_ready"])
        self.assertFalse(self.room.rps.done)
        self.assertIsNone(self.room.game)

        host_view = rps_payload(self.room, "host-id")
        self.assertEqual(host_view["your_choice"], "rock")

    def test_tie_clears_choices_and_starts_new_round(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        result = play_rps(self.room, "rock", "rock")

        self.assertEqual(result["status"], "tie")
        self.assertIsNone(self.room.game)
        self.assertEqual(self.room.rps.round_number, 2)
        self.assertEqual(self.room.rps.choices, {})
        messages = [event["message"] for event in self.room.event_log]
        self.assertTrue(any("平局" in message for message in messages))

    def test_winner_becomes_first_player_and_initial_hands_match_rules(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        result = play_rps(self.room, "scissors", "rock")

        self.assertEqual(result["status"], "resolved")
        game = self.room.game
        self.assertIsNotNone(game)
        self.assertEqual(game.player_order, ["guest-id", "host-id"])
        self.assertEqual(game.current_player_id, "guest-id")
        self.assertEqual(hand_counts(game, "guest-id"), (1, 2))
        self.assertEqual(hand_counts(game, "host-id"), (1, 3))
        self.assertEqual(result["result"]["first_player_id"], "guest-id")
        self.assertEqual(result["result"]["second_player_id"], "host-id")

    def test_same_player_cannot_choose_twice_in_one_round(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        process_game_action(self.room, self.host, {"type": "rps_choice", "choice": "rock"})
        with self.assertRaises(GameRuleError):
            process_game_action(
                self.room, self.host, {"type": "rps_choice", "choice": "paper"}
            )

    def test_invalid_choice_is_rejected(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        with self.assertRaises(GameRuleError):
            process_game_action(
                self.room, self.host, {"type": "rps_choice", "choice": "laser"}
            )

    def test_game_actions_are_rejected_during_rps(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.host, {"type": "draw_number"})

    def test_host_can_start_game_and_room_gets_independent_state(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        play_rps(self.room)
        self.assertIsNotNone(self.room.game)
        self.assertEqual(self.room.game.player_order, ["host-id", "guest-id"])
        self.assertEqual(len(self.room.game.cups), 8)

        other_room = Room("654321", players=[
            Player("a", "A", "ta", connected=True),
            Player("b", "B", "tb", connected=True),
        ])
        start_game(other_room)
        self.assertIsNot(self.room.game, other_room.game)

    def test_guest_cannot_start_game(self):
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.guest, {"type": "start_game"})
        self.assertIsNone(self.room.game)
        self.assertIsNone(self.room.rps)

    def test_game_cannot_start_until_both_players_connected(self):
        self.guest.connected = False
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.host, {"type": "start_game"})
        self.assertIsNone(self.room.rps)

    def test_each_player_state_contains_only_own_hand(self):
        start_game(self.room)
        host_state = self.room.game.private_state("host-id")
        guest_state = self.room.game.private_state("guest-id")
        self.assertEqual(host_state["your_player_id"], "host-id")
        self.assertEqual(guest_state["your_player_id"], "guest-id")
        self.assertIn("your_hand", host_state)
        self.assertIn("your_hand", guest_state)
        self.assertNotIn("opponent_hand", host_state)
        self.assertNotIn("opponent_hand", guest_state)
        self.assertEqual(
            host_state["opponent_hand_count"],
            len(self.room.game.players["guest-id"].hand),
        )

    def test_authenticated_player_action_routes_to_engine(self):
        start_game(self.room)
        game = self.room.game
        function_card = playable_function_card(game, "host-id")
        result = process_game_action(self.room, self.host, {
            "type": "play_function",
            "card_instance_id": function_card.instance_id,
        })
        self.assertIn(result["status"], {"resolved", "awaiting_veto"})
        self.assertTrue(self.room.event_log)

    def test_wrong_player_cannot_act_out_of_turn(self):
        start_game(self.room)
        game = self.room.game
        function_card = playable_function_card(game, "guest-id")
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.guest, {
                "type": "play_function",
                "card_instance_id": function_card.instance_id,
            })

    def test_missing_game_rejects_game_actions(self):
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.host, {"type": "draw_number"})

    def test_turn_start_is_written_to_event_log(self):
        start_game(self.room)
        messages = [event["message"] for event in self.room.event_log]
        self.assertIn("轮到 房主（第 1 回合）", messages)

        game = self.room.game
        number = next(card for card in game.players["host-id"].hand if card.kind.value == "number")
        game.phase = "number"
        game.number_plays_remaining = 1
        process_game_action(self.room, self.host, {
            "type": "play_number",
            "card_instance_id": number.instance_id,
            "cup_index": 0,
        })

        messages = [event["message"] for event in self.room.event_log]
        self.assertIn("轮到 好友（第 2 回合）", messages)

    def test_skipped_turn_is_visible_in_event_log(self):
        start_game(self.room)
        game = self.room.game
        game.players["guest-id"].skip_function_phase_next = True
        game.players["guest-id"].skip_number_phase_next = True
        number = next(card for card in game.players["host-id"].hand if card.kind.value == "number")
        game.phase = "number"
        game.number_plays_remaining = 1
        process_game_action(self.room, self.host, {
            "type": "play_number",
            "card_instance_id": number.instance_id,
            "cup_index": 0,
        })

        messages = [event["message"] for event in self.room.event_log]
        self.assertTrue(any("好友" in message and "均被跳过" in message for message in messages))
        self.assertIn("轮到 房主（第 3 回合）", messages)

    def test_auto_end_function_phase_is_written_to_event_log(self):
        start_game(self.room)
        game = self.room.game
        game.players["host-id"].hand.clear()
        game.players["guest-id"].hand.clear()
        skip = build_deck({"FUN_SKIP": 1}, shuffle=False)[0]
        game.players["host-id"].hand.append(skip)
        game.current_player_id = "host-id"
        game.phase = "function"
        process_game_action(self.room, self.host, {
            "type": "play_function",
            "card_instance_id": skip.instance_id,
        })

        messages = [event["message"] for event in self.room.event_log]
        self.assertIn("房主 没有可主动打出的功能牌，自动进入数字牌阶段", messages)

    def test_end_game_request_immediately_finishes_and_requester_loses(self):
        start_game(self.room)
        game = self.room.game

        result = process_game_action(self.room, self.host, {"type": "request_end_game"})

        self.assertEqual(result["status"], "game_over")
        self.assertTrue(game.game_over)
        self.assertEqual(game.phase, "finished")
        self.assertEqual(result["winner_id"], "guest-id")
        self.assertEqual(game.winner_id, "guest-id")
        messages = [event["message"] for event in self.room.event_log]
        self.assertIn("房主 发起结束游戏，判定为输家", messages)
        self.assertIn("游戏结束，好友 获胜", messages)

    def test_end_game_request_is_rejected_after_game_over(self):
        start_game(self.room)
        process_game_action(self.room, self.host, {"type": "request_end_game"})

        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.guest, {"type": "request_end_game"})


if __name__ == "__main__":
    unittest.main()
