import unittest

from fastapi.testclient import TestClient

from app.main import app


class WebSocketProtocolTests(unittest.TestCase):
    def test_guest_can_rejoin_full_room_with_saved_token(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

            with client.websocket_connect(
                f"/ws/{code}?token={guest['player_token']}"
            ) as ws_guest:
                self.assertEqual(ws_guest.receive_json()["type"], "room_state")

            response = client.post(
                f"/api/rooms/{code}/join",
                json={"nickname": "Bob", "player_token": guest["player_token"]},
            )
            self.assertEqual(response.status_code, 200)
            rejoined = response.json()
            self.assertEqual(rejoined["player_id"], guest["player_id"])
            self.assertEqual(rejoined["player_token"], guest["player_token"])
            self.assertEqual(rejoined["room"]["player_count"], 2)
            self.assertEqual(
                rejoined["room"]["players"][1]["player_id"], guest["player_id"]
            )

            with client.websocket_connect(
                f"/ws/{code}?token={rejoined['player_token']}"
            ) as ws_guest:
                state = ws_guest.receive_json()
                self.assertEqual(state["type"], "room_state")
                self.assertEqual(state["room"]["players"][1]["seat"], 2)
                self.assertTrue(state["room"]["players"][1]["connected"])

            blocked = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Charlie"}
            )
            self.assertEqual(blocked.status_code, 409)
            self.assertEqual(blocked.json()["detail"], "房间已满，无法加入")

    def test_rps_then_start_game_broadcasts_private_states_and_rejects_wrong_turn(self):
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
                    host_messages = [ws_host.receive_json() for _ in range(2)]
                    guest_messages = [ws_guest.receive_json() for _ in range(1)]
                    host_room = next(m["room"] for m in host_messages if m["type"] == "room_state")
                    self.assertFalse(host_room["game_started"])
                    self.assertEqual(host_room["status"], "rps")
                    self.assertEqual(
                        next(m["rps"] for m in host_messages if m["type"] == "room_state")["phase"],
                        "choosing",
                    )
                    self.assertEqual(
                        next(m["rps"] for m in guest_messages if m["type"] == "room_state")["phase"],
                        "choosing",
                    )

                    ws_host.send_json({"type": "rps_choice", "choice": "rock"})
                    [ws_host.receive_json() for _ in range(2)]
                    guest_after_host = ws_guest.receive_json()
                    self.assertIsNone(guest_after_host["rps"]["your_choice"])
                    self.assertIsNone(guest_after_host["rps"]["result"])
                    self.assertTrue(guest_after_host["rps"]["opponent_ready"])

                    ws_guest.send_json({"type": "rps_choice", "choice": "scissors"})
                    guest_final = [ws_guest.receive_json() for _ in range(3)]
                    host_final = [ws_host.receive_json() for _ in range(2)]
                    host_game = next(m["game"] for m in host_final if m["type"] == "game_state")
                    guest_game = next(m["game"] for m in guest_final if m["type"] == "game_state")

                    self.assertEqual(host_game["your_player_id"], host["player_id"])
                    self.assertEqual(guest_game["your_player_id"], guest["player_id"])
                    self.assertEqual(host_game["current_player_id"], host["player_id"])
                    self.assertEqual(guest_game["current_player_id"], host["player_id"])
                    self.assertEqual(len(host_game["your_hand"]), 3)
                    self.assertEqual(len(guest_game["your_hand"]), 4)
                    self.assertNotIn("opponent_hand", host_game)
                    self.assertNotIn("opponent_hand", guest_game)

                    host_result = next(
                        m["rps"] for m in host_final if m["type"] == "game_state"
                    )["result"]
                    guest_result = next(
                        m["rps"] for m in guest_final if m["type"] == "game_state"
                    )["result"]
                    self.assertEqual(host_result, guest_result)
                    self.assertEqual(host_result["first_player_id"], host["player_id"])
                    self.assertEqual(host_result["second_player_id"], guest["player_id"])

                    ws_guest.send_json({"type": "draw_number"})
                    error = ws_guest.receive_json()
                    self.assertEqual(error["type"], "action_error")
                    self.assertIn("还没有轮到你", error["message"])

    def test_end_game_request_immediately_finishes_and_requester_loses(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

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
                    [ws_guest.receive_json() for _ in range(3)]
                    [ws_host.receive_json() for _ in range(2)]

                    ws_host.send_json({"type": "request_end_game"})
                    host_messages = [ws_host.receive_json() for _ in range(3)]
                    guest_messages = [ws_guest.receive_json() for _ in range(2)]

                    for messages in (host_messages, guest_messages):
                        game_payload = next(
                            m["game"] for m in messages if m["type"] == "game_state"
                        )
                        self.assertTrue(game_payload["game_over"])
                        self.assertEqual(game_payload["phase"], "finished")
                        self.assertEqual(game_payload["winner_id"], guest["player_id"])

    def test_restart_game_after_settlement_returns_to_new_rps(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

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
                    [ws_guest.receive_json() for _ in range(3)]
                    [ws_host.receive_json() for _ in range(2)]

                    # 对局尚未结束时不能重开。
                    ws_host.send_json({"type": "restart_game"})
                    error = ws_host.receive_json()
                    self.assertEqual(error["type"], "action_error")
                    self.assertIn("尚未结束", error["message"])

                    ws_host.send_json({"type": "request_end_game"})
                    [ws_host.receive_json() for _ in range(3)]
                    [ws_guest.receive_json() for _ in range(2)]

                    # 结算后由非房主发起再来一局，双方都回到第一轮猜拳。
                    ws_guest.send_json({"type": "restart_game"})
                    host_after = [ws_host.receive_json() for _ in range(1)]
                    guest_after = [ws_guest.receive_json() for _ in range(2)]

                    for messages in (host_after, guest_after):
                        state = next(
                            m for m in messages if m["type"] == "room_state"
                        )
                        self.assertFalse(state["room"]["game_started"])
                        self.assertEqual(state["room"]["status"], "rps")
                        self.assertEqual(state["rps"]["phase"], "choosing")
                        self.assertEqual(state["rps"]["round"], 1)
                        self.assertFalse(state["rps"]["you_ready"])
                        self.assertFalse(state["rps"]["opponent_ready"])

    def test_rps_tie_advances_round_and_clears_choices(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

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

                    ws_guest.send_json({"type": "rps_choice", "choice": "rock"})
                    guest_messages = [ws_guest.receive_json() for _ in range(2)]
                    host_message = ws_host.receive_json()

            host_rps = host_message["rps"]
            guest_rps = next(m["rps"] for m in guest_messages if m["type"] == "room_state")
            for payload in (host_rps, guest_rps):
                self.assertEqual(payload["phase"], "choosing")
                self.assertEqual(payload["round"], 2)
                self.assertFalse(payload["you_ready"])
                self.assertIsNone(payload["your_choice"])
                self.assertFalse(payload["opponent_ready"])
                self.assertTrue(payload["result"]["tie"])
                self.assertEqual(payload["result"]["round"], 1)

    def test_microphone_and_speaker_work_independently_in_both_directions(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                ws_host.receive_json()
                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    ws_host.receive_json()
                    ws_guest.receive_json()

                    ws_host.send_json({"type": "voice_mic_on"})
                    for ws in (ws_host, ws_guest):
                        state = ws.receive_json()
                        self.assertEqual(
                            state["room"]["microphone_player_ids"], [host["player_id"]]
                        )
                        self.assertEqual(state["room"]["speaker_player_ids"], [])

                    # 只有话筒、对方听筒未开启时不能发信令，也不要求对方开话筒。
                    ws_host.send_json({
                        "type": "voice_signal",
                        "stream_sender_id": host["player_id"],
                        "signal": {"type": "offer", "sdp": "v=0 early"},
                    })
                    error = ws_host.receive_json()
                    self.assertEqual(error["type"], "action_error")
                    self.assertEqual(error["action"], "voice_signal")

                    ws_guest.send_json({"type": "voice_speaker_on"})
                    for ws in (ws_host, ws_guest):
                        state = ws.receive_json()
                        self.assertEqual(
                            state["room"]["speaker_player_ids"], [guest["player_id"]]
                        )

                    offer = {"type": "offer", "sdp": "v=0 host", "ignored": True}
                    ws_host.send_json({
                        "type": "voice_signal",
                        "stream_sender_id": host["player_id"],
                        "signal": offer,
                    })
                    routed = ws_guest.receive_json()
                    self.assertEqual(routed["type"], "voice_signal")
                    self.assertEqual(routed["sender_id"], host["player_id"])
                    self.assertEqual(routed["stream_sender_id"], host["player_id"])
                    self.assertEqual(
                        routed["signal"], {"type": "offer", "sdp": "v=0 host"}
                    )
                    ws_host.send_json({"type": "ping"})
                    self.assertEqual(ws_host.receive_json()["type"], "pong")

                    ws_guest.send_json({
                        "type": "voice_signal",
                        "stream_sender_id": host["player_id"],
                        "signal": {"type": "answer", "sdp": "v=0 guest"},
                    })
                    routed = ws_host.receive_json()
                    self.assertEqual(routed["sender_id"], guest["player_id"])
                    self.assertEqual(routed["stream_sender_id"], host["player_id"])
                    self.assertEqual(routed["signal"]["type"], "answer")
                    ws_guest.send_json({"type": "ping"})
                    self.assertEqual(ws_guest.receive_json()["type"], "pong")

                    candidate = {
                        "candidate": "candidate:host",
                        "sdpMid": "0",
                        "sdpMLineIndex": 0,
                        "usernameFragment": "host",
                    }
                    ws_host.send_json({
                        "type": "voice_signal",
                        "stream_sender_id": host["player_id"],
                        "signal": candidate,
                    })
                    self.assertEqual(ws_guest.receive_json()["signal"], candidate)

                    # 反向音频使用另一话筒 ID，不依赖座位或双方同时开话筒。
                    ws_guest.send_json({"type": "voice_mic_on"})
                    ws_host.receive_json()
                    ws_guest.receive_json()
                    ws_host.send_json({"type": "voice_speaker_on"})
                    for ws in (ws_host, ws_guest):
                        state = ws.receive_json()
                        self.assertEqual(
                            state["room"]["microphone_player_ids"],
                            [host["player_id"], guest["player_id"]],
                        )
                        self.assertEqual(
                            state["room"]["speaker_player_ids"],
                            [host["player_id"], guest["player_id"]],
                        )

                    ws_guest.send_json({
                        "type": "voice_signal",
                        "stream_sender_id": guest["player_id"],
                        "signal": {"type": "offer", "sdp": "v=0 reverse"},
                    })
                    routed = ws_host.receive_json()
                    self.assertEqual(routed["stream_sender_id"], guest["player_id"])
                    ws_host.send_json({
                        "type": "voice_signal",
                        "stream_sender_id": guest["player_id"],
                        "signal": {"type": "answer", "sdp": "v=0 reverse answer"},
                    })
                    routed = ws_guest.receive_json()
                    self.assertEqual(routed["stream_sender_id"], guest["player_id"])
                    self.assertEqual(routed["signal"]["type"], "answer")

                    # 每个开关只影响自己，对方的话筒/听筒状态保持开启。
                    ws_host.send_json({"type": "voice_speaker_off"})
                    for ws in (ws_host, ws_guest):
                        state = ws.receive_json()
                        self.assertEqual(
                            state["room"]["speaker_player_ids"], [guest["player_id"]]
                        )
                        self.assertEqual(
                            state["room"]["microphone_player_ids"],
                            [host["player_id"], guest["player_id"]],
                        )
                    ws_guest.send_json({"type": "voice_mic_off"})
                    for ws in (ws_host, ws_guest):
                        state = ws.receive_json()
                        self.assertEqual(
                            state["room"]["microphone_player_ids"], [host["player_id"]]
                        )
                        self.assertEqual(
                            state["room"]["speaker_player_ids"], [guest["player_id"]]
                        )

    def test_voice_disconnect_and_replacement_only_reset_own_devices(self):
        with TestClient(app) as client:
            host = client.post("/api/rooms", json={"nickname": "Alice"}).json()
            code = host["room"]["code"]
            guest = client.post(
                f"/api/rooms/{code}/join", json={"nickname": "Bob"}
            ).json()

            with client.websocket_connect(
                f"/ws/{code}?token={host['player_token']}"
            ) as ws_host:
                ws_host.receive_json()
                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    ws_host.receive_json()
                    ws_guest.receive_json()
                    for action in (
                        "voice_mic_on", "voice_speaker_on",
                    ):
                        ws_host.send_json({"type": action})
                        ws_host.receive_json()
                        ws_guest.receive_json()
                    for action in (
                        "voice_mic_on", "voice_speaker_on",
                    ):
                        ws_guest.send_json({"type": action})
                        ws_host.receive_json()
                        ws_guest.receive_json()

                # 客人断线只移除客人的设备，房主的话筒和听筒仍然开启。
                state = ws_host.receive_json()
                self.assertEqual(
                    state["room"]["microphone_player_ids"], [host["player_id"]]
                )
                self.assertEqual(
                    state["room"]["speaker_player_ids"], [host["player_id"]]
                )

                with client.websocket_connect(
                    f"/ws/{code}?token={guest['player_token']}"
                ) as ws_guest:
                    ws_host.receive_json()
                    resumed = ws_guest.receive_json()
                    self.assertEqual(resumed["room"]["microphone_player_ids"], [host["player_id"]])
                    self.assertEqual(resumed["room"]["speaker_player_ids"], [host["player_id"]])

                    ws_guest.send_json({"type": "voice_mic_on"})
                    ws_host.receive_json()
                    ws_guest.receive_json()

                    # 房主换连接只重置房主设备，客人的话筒保持开启。
                    with client.websocket_connect(
                        f"/ws/{code}?token={host['player_token']}"
                    ) as ws_host_new:
                        replaced_host = ws_host_new.receive_json()
                        replaced_guest = ws_guest.receive_json()
                        for payload in (replaced_host, replaced_guest):
                            self.assertEqual(
                                payload["room"]["microphone_player_ids"],
                                [guest["player_id"]],
                            )
                            self.assertEqual(payload["room"]["speaker_player_ids"], [])

                        # 新连接可以重新开启；旧 socket 的清理不会误删其他成员。
                        ws_host_new.send_json({"type": "voice_mic_on"})
                        for ws in (ws_host_new, ws_guest):
                            state = ws.receive_json()
                            self.assertEqual(
                                state["room"]["microphone_player_ids"],
                                [host["player_id"], guest["player_id"]],
                            )


if __name__ == "__main__":
    unittest.main()
