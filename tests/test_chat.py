"""房间实时聊天功能测试。

用法：
    python -m unittest -v test_chat.py
    python -m unittest -v test_chat.py ChatWebSocketTests.test_players_can_chat_before_game_starts
"""

import unittest

from fastapi.testclient import TestClient

from app.main import app, normalize_chat_text


def create_room_with_two_players(client, host_name="Alice", guest_name="Bob"):
    host = client.post("/api/rooms", json={"nickname": host_name}).json()
    code = host["room"]["code"]
    guest = client.post(
        f"/api/rooms/{code}/join", json={"nickname": guest_name}
    ).json()
    return host, guest, code


class ChatTextValidationTests(unittest.TestCase):
    def test_text_is_trimmed_and_whitespace_collapsed(self):
        self.assertEqual(normalize_chat_text("  你好   喵  "), "你好 喵")

    def test_empty_and_non_string_text_rejected(self):
        for value in ("", "   ", None, 123):
            with self.assertRaises(ValueError):
                normalize_chat_text(value)

    def test_overlong_text_rejected(self):
        with self.assertRaises(ValueError):
            normalize_chat_text("喵" * 201)


class ChatWebSocketTests(unittest.TestCase):
    def test_players_can_chat_before_game_starts(self):
        with TestClient(app) as client:
            host, guest, code = create_room_with_two_players(client)

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                self.assertEqual(ws_host.receive_json()["type"], "room_state")

                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    self.assertEqual(ws_host.receive_json()["type"], "room_state")
                    self.assertEqual(ws_guest.receive_json()["type"], "room_state")

                    ws_host.send_json({"type": "chat_message", "text": "  准备好了吗？  "})
                    host_echo = ws_host.receive_json()
                    guest_inbox = ws_guest.receive_json()

                    self.assertEqual(host_echo["type"], "chat_message")
                    self.assertEqual(guest_inbox["type"], "chat_message")
                    payload = guest_inbox["message"]
                    self.assertEqual(payload["sender_id"], host["player_id"])
                    self.assertEqual(payload["nickname"], "Alice")
                    self.assertEqual(payload["text"], "准备好了吗？")
                    self.assertRegex(payload["time"], r"^\d{2}:\d{2}:\d{2}$")
                    self.assertFalse(payload["is_system"])
                    self.assertEqual(host_echo["message"]["id"], payload["id"])

                    ws_guest.send_json({"type": "chat_message", "text": "随时可以"})
                    guest_echo = ws_guest.receive_json()
                    host_inbox = ws_host.receive_json()

                    self.assertEqual(guest_echo["message"]["sender_id"], guest["player_id"])
                    self.assertEqual(guest_echo["message"]["nickname"], "Bob")
                    self.assertEqual(host_inbox["message"]["text"], "随时可以")

    def test_chat_history_is_replayed_on_reconnect(self):
        with TestClient(app) as client:
            host, guest, code = create_room_with_two_players(client)

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                ws_host.receive_json()
                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    ws_host.receive_json()
                    ws_guest.receive_json()

                    ws_host.send_json({"type": "chat_message", "text": "这条要保留"})
                    ws_host.receive_json()
                    ws_guest.receive_json()

            with client.websocket_connect(
                f"/ws/{code}?token={guest['player_token']}"
            ) as ws_reconnected:
                state = ws_reconnected.receive_json()
                self.assertEqual(state["type"], "room_state")
                self.assertIn("chat", state)
                texts = [message["text"] for message in state["chat"]]
                self.assertIn("这条要保留", texts)
                self.assertTrue(any(message["is_system"] for message in state["chat"]))

    def test_invalid_messages_return_chat_error(self):
        with TestClient(app) as client:
            host, guest, code = create_room_with_two_players(client)

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                ws_host.receive_json()
                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    ws_host.receive_json()
                    ws_guest.receive_json()

                    for text in ("   ", "喵" * 201, 123):
                        ws_host.send_json({"type": "chat_message", "text": text})
                        error = ws_host.receive_json()
                        self.assertEqual(error["type"], "chat_error")

                    ws_guest.send_json({"type": "chat_message", "text": "正常消息"})
                    self.assertEqual(ws_host.receive_json()["type"], "chat_message")
                    self.assertEqual(ws_guest.receive_json()["message"]["text"], "正常消息")

    def test_chat_still_works_during_game(self):
        with TestClient(app) as client:
            host, guest, code = create_room_with_two_players(client)

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                ws_host.receive_json()
                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    ws_host.receive_json()
                    ws_guest.receive_json()

                    ws_host.send_json({"type": "start_game"})
                    [ws_host.receive_json() for _ in range(2)]
                    ws_guest.receive_json()

                    ws_host.send_json({"type": "rps_choice", "choice": "rock"})
                    [ws_host.receive_json() for _ in range(2)]
                    ws_guest.receive_json()

                    ws_guest.send_json({"type": "rps_choice", "choice": "scissors"})
                    host_messages = [ws_host.receive_json() for _ in range(2)]
                    guest_messages = [ws_guest.receive_json() for _ in range(3)]
                    self.assertTrue(any(m["type"] == "game_state" for m in host_messages))
                    self.assertTrue(any(m["type"] == "game_state" for m in guest_messages))

                    ws_guest.send_json({"type": "chat_message", "text": "对局中也能聊天"})
                    self.assertEqual(ws_host.receive_json()["type"], "chat_message")
                    chat_message = ws_guest.receive_json()
                    self.assertEqual(chat_message["type"], "chat_message")
                    self.assertEqual(chat_message["message"]["text"], "对局中也能聊天")

                    # 聊天不会打断 WebSocket 主循环，也不会被当作游戏操作。
                    ws_host.send_json({"type": "ping"})
                    self.assertEqual(ws_host.receive_json()["type"], "pong")

                    room = client.get(f"/api/rooms/{code}").json()["room"]
                    self.assertTrue(room["game_started"])


if __name__ == "__main__":
    unittest.main()
