import unittest

from card_catalog import build_deck
from effect_engine import GameRuleError
from main import Player, Room, process_game_action


class RoomGameIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.host = Player("host-id", "房主", "host-token", connected=True)
        self.guest = Player("guest-id", "好友", "guest-token", connected=True)
        self.room = Room("123456", players=[self.host, self.guest])

    def test_host_can_start_game_and_room_gets_independent_state(self):
        result = process_game_action(self.room, self.host, {"type": "start_game"})
        self.assertEqual(result["status"], "started")
        self.assertIsNotNone(self.room.game)
        self.assertEqual(self.room.game.player_order, ["host-id", "guest-id"])
        self.assertEqual(len(self.room.game.cups), 8)

        other_room = Room("654321", players=[
            Player("a", "A", "ta", connected=True),
            Player("b", "B", "tb", connected=True),
        ])
        process_game_action(other_room, other_room.players[0], {"type": "start_game"})
        self.assertIsNot(self.room.game, other_room.game)

    def test_guest_cannot_start_game(self):
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.guest, {"type": "start_game"})
        self.assertIsNone(self.room.game)

    def test_game_cannot_start_until_both_players_connected(self):
        self.guest.connected = False
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.host, {"type": "start_game"})

    def test_each_player_state_contains_only_own_hand(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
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
        process_game_action(self.room, self.host, {"type": "start_game"})
        game = self.room.game
        function_card = next(
            card for card in game.players["host-id"].hand
            if card.kind.value == "function" and card.effect_key != "cancel_opponent_function"
        )
        result = process_game_action(self.room, self.host, {
            "type": "play_function",
            "card_instance_id": function_card.instance_id,
        })
        self.assertIn(result["status"], {"resolved", "awaiting_veto"})
        self.assertTrue(self.room.event_log)

    def test_wrong_player_cannot_act_out_of_turn(self):
        process_game_action(self.room, self.host, {"type": "start_game"})
        game = self.room.game
        function_card = next(
            card for card in game.players["guest-id"].hand
            if card.kind.value == "function" and card.effect_key != "cancel_opponent_function"
        )
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.guest, {
                "type": "play_function",
                "card_instance_id": function_card.instance_id,
            })

    def test_missing_game_rejects_game_actions(self):
        with self.assertRaises(GameRuleError):
            process_game_action(self.room, self.host, {"type": "draw_number"})


if __name__ == "__main__":
    unittest.main()
