import unittest
from fastapi.testclient import TestClient

from main import app


class WebSocketProtocolTests(unittest.TestCase):
    def test_start_game_broadcasts_player_private_states_and_rejects_wrong_turn(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                self.assertEqual(ws_host.receive_json()["type"], "room_state")

                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    self.assertEqual(ws_host.receive_json()["type"], "room_state")
                    self.assertEqual(ws_guest.receive_json()["type"], "room_state")

                    ws_host.send_json({"type": "start_game"})
                    host_messages = [ws_host.receive_json() for _ in range(3)]
                    guest_messages = [ws_guest.receive_json() for _ in range(2)]
                    host_game = next(m["game"] for m in host_messages if m["type"] == "game_state")
                    guest_game = next(m["game"] for m in guest_messages if m["type"] == "game_state")

                    self.assertEqual(host_game["your_player_id"], host["player_id"])
                    self.assertEqual(guest_game["your_player_id"], guest["player_id"])
                    self.assertGreater(len(host_game["your_hand"]), 0)
                    self.assertGreater(len(guest_game["your_hand"]), 0)
                    self.assertNotIn("opponent_hand", host_game)
                    self.assertNotIn("opponent_hand", guest_game)

                    ws_guest.send_json({"type": "draw_number"})
                    error = ws_guest.receive_json()
                    self.assertEqual(error["type"], "action_error")
                    self.assertIn("还没有轮到你", error["message"])


if __name__ == "__main__":
    unittest.main()
