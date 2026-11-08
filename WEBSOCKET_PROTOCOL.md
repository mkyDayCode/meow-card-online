# WebSocket 对战消息协议（v0.4）

连接地址：`/ws/{room_code}?token={player_token}`

玩家身份从 token 对应的 WebSocket 连接确定。客户端不得传入或覆盖 `player_id`。

## 客户端 -> 服务端

| type | 额外字段 | 用途 |
|---|---|---|
| `ping` | 无 | 心跳 |
| `start_game` | 无 | 房主开始游戏 |
| `play_function` | `card_instance_id`, 可选 `params` | 打出功能牌 |
| `veto` | `card_instance_id` | 使用否决喵 |
| `pass_reaction` | 无 | 放弃否决 |
| `choose_discard` | `card_instance_id` | 完成贪心喵/过河拆喵弃牌选择 |
| `end_function_phase` | 无 | 主动结束功能牌阶段 |
| `play_number` | `card_instance_id`, `cup_index` | 将数字牌放入 0～7 号格子 |
| `draw_number` | 无 | 摸一张数字牌并结束数字牌阶段 |

变色喵参数示例：

```json
{
  "type": "play_function",
  "card_instance_id": "FUN_COLOR_SHIFT-001",
  "params": {"cup_index": 0, "new_color": "blue"}
}
```

变小喵、拆迁喵参数示例：

```json
{
  "type": "play_function",
  "card_instance_id": "FUN_SHRINK-001",
  "params": {"cup_index": 0}
}
```

## 服务端 -> 客户端

- `room_state`：公开房间信息和在线状态。
- `game_state`：公共棋盘、回合、分数、牌堆数量，以及当前连接玩家自己的手牌。
- `action_result`：当前操作结算结果。
- `action_error`：规则或参数校验错误。
- `pong`：心跳响应。

`game_state.game.your_hand` 只包含接收该消息的玩家自己的手牌；对手只收到 `opponent_hand_count`。过河拆喵的随机展示牌只会放在选择玩家的 `your_pending_choice` 中。
