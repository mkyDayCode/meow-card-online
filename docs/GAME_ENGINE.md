# 功能牌效果引擎

`effect_engine.py` 是独立的 Python 规则引擎，不依赖 FastAPI、WebSocket 或前端。
当前版本根据用户提供的《喵喵牌规则.pdf》实现双人功能版规则。

## 已实现的 12 种功能牌

| 功能牌 | 实现行为 |
|---|---|
| 跳过喵 | 标记对方下回合跳过数字牌阶段 |
| 冰冻喵 | 标记对方下回合跳过功能牌阶段 |
| 否决喵 | 对方打出功能牌时打开响应窗口；使用后原功能牌失效 |
| 发财喵 | 抽取 2 张数字牌 |
| 贪心喵 | 抽取 2 张功能牌，然后选择自己手牌中的 1 张弃置 |
| 过河拆喵 | 随机查看对方最多 3 张手牌，选择其中 1 张弃置 |
| 顺手牵喵 | 从双方之前打出的最近 5 张功能牌中随机取 1 张加入自己手牌 |
| 变色喵 | 将指定格子改为红/蓝/绿/黄或普通格 |
| 破产喵 | 双方手牌中的所有数字牌进入弃牌堆 |
| 变小喵 | 将对方一个已放置喵的分数设为 1，格子颜色不变 |
| 拆迁喵 | 选择任何一个已经放置喵的格子，将原牌废弃 |
| 兴奋喵 | 本回合数字牌阶段可以打出 2 张数字牌 |

## 对局流程与限制

- 开局先手获得 2 张数字牌 + 1 张功能牌（共 3 张）；后手获得 3 张数字牌 + 1 张功能牌（共 4 张）。
- 已确认：每回合开始时补 1 张功能牌，但双方各自的第一个回合不补；手牌已满 10 张时该牌直接爆牌（由 `GAME_RULES["turn_start_function_grant"]` 与 `turn_start_function_grant_skips_first_turn` 控制）。
- 手牌上限为 10 张（数字牌 + 功能牌）。
- 先手首回合不跳过功能牌阶段，由玩家主动结束；后手及后续回合流程相同。
- 功能牌阶段可以连续使用多张功能牌，也可以主动结束。
- 没有可主动打出的功能牌时，功能牌阶段自动结束。
- 功能牌结算时，如果对方持有否决喵，会打开响应窗口；对方可以否决或放弃响应。
- 数字牌阶段选择打出数字牌或摸一张数字牌。摸牌后本回合结束。
- 兴奋喵允许打出两张数字牌；打出第一张后若还有一次权限，仍留在数字牌阶段。
- 3×3 九宫格：中央为发牌区（不参与计分、不可被功能牌选中），周围 8 个有效杯位全部放置后结束本局，按双方得分判定胜负。
- 超过手牌上限的抽牌直接爆牌，不进入弃牌堆。

## 代码用法

```python
from effect_engine import GameState

game = GameState.new_game(
    "p1", "玩家一",
    "p2", "玩家二",
    seed=42,
    cup_colors=["red", "blue", "green", "yellow",
                "normal", "red", "blue", "green"],
)

# 查询玩家自己的私有状态（不会返回对方手牌明细）
p1_state = game.private_state("p1")

# 从自己的手牌中找到一张功能牌
card = next(
    c for c in game.players["p1"].hand
    if c.effect_key == "skip_opponent_number_phase"
)
result = game.play_function("p1", card.instance_id)

# 如果对方持有否决喵，必须由对方响应：
if result["status"] == "awaiting_veto":
    veto = next(
        (c for c in game.players["p2"].hand
         if c.effect_key == "cancel_opponent_function"),
        None,
    )
    if veto:
        game.respond_veto("p2", veto.instance_id)
    else:
        game.pass_reaction("p2")

# 如果功能牌阶段没有可主动打出的牌，会自动进入数字牌阶段。
# 否则玩家可以主动结束功能牌阶段。
if game.phase == "function":
    game.end_function_phase("p1")
```

### 需要玩家选择的效果

贪心喵、过河拆喵会产生 `pending_choice`。选择时调用：

```python
game.choose_discard("p1", card_instance_id)
```

过河拆喵的随机展示牌只会出现在执行者的 `private_state("p1")["your_pending_choice"]` 中，不会进入公共状态。

### 功能牌参数

变色喵：

```python
game.play_function(
    "p1",
    card_instance_id,
    params={"cup_index": 0, "new_color": "blue"},
)
```

变小喵、拆迁喵：

```python
game.play_function(
    "p1",
    card_instance_id,
    params={"cup_index": 0},
)
```

杯位索引（`cup_index`）在代码中为 `0～7`，只对应 8 个有效杯位，中央发牌区不是杯位、不接受放牌。九宫格位置（`slot`）为 `0～8`，其中 `4` 是中央发牌区，其余 `0,1,2,3,5,6,7,8` 依次对应 `cup_index` `0～7`。

## 重要实现边界

1. **否决喵的反制链**：PDF 说明否决喵可以在任意时刻否决对手功能牌，但没有说明否决喵能否再被另一张否决喵反制。本版本先实现单层响应，不自行增加无限反制链。
2. **顺手牵喵的历史范围**：按“双方打出的最近 5 张功能牌”处理；当前这张顺手牵喵在自身效果结算完成后才进入历史，避免抽回正在结算的牌。
3. **格子初始颜色**：已确认棋盘为 4 个彩色杯（红、蓝、绿、黄各 1）+ 4 个白色普通杯；杯位的具体摆放顺序原版未给出，默认按 seed 随机（同 seed 可复现），也可由调用方传入 `cup_colors` 覆盖。
4. **计分**：目前沿用项目现有基础规则假设：普通格按数字原分、同色格双倍、异色格 0 分；变小喵的 1 分覆盖优先。该计分细节不在这份功能版 PDF 的 5 页说明中，后续应以计分规则截图核对。
5. **数字牌数量**：PDF 未给出数字牌实体张数，默认数字牌牌库仍是开发占位配置；功能牌数量则采用已确认的 27 张。
6. **联机接入**：引擎和单元测试已完成，但本阶段还没有把所有游戏动作接入房间 WebSocket。下一阶段需要把 `GameState` 存入 `Room`，并根据 `private_state(player_id)` 分别向两名玩家发送状态。
