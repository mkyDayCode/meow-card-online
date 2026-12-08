const $ = (id) => document.getElementById(id);
let activeRoom = null;
let socket = null;
let reconnectTimer = null;
let roomState = null;
let gameState = null;
let rpsState = null;
let rpsDismissed = false;
let rpsPendingChoice = null;
let rpsPendingRound = null;
let events = [];
let selectedNumberCardId = null;
let pendingTargetCard = null;
let chatMessages = [];
let lastHandIds = new Set();
let lastFunctionKey = null;
let initialDealAnimated = false;
let chatAutoCollapsed = false;
let voiceStream = null;
let voiceOutgoing = null;
let voiceIncoming = null;
let voiceMicrophoneIds = [];
let voiceSpeakerIds = [];
let voiceMicStarting = false;
let voiceMicRequested = false;
let voiceMicAcknowledged = false;
let voiceSpeakerRequested = false;
let voiceSpeakerAcknowledged = false;
let voiceMicSession = 0;
let voiceSession = 0;
let voiceMicError = "";
let voiceSpeakerError = "";
let voiceNotice = "";
let voiceDeferredSignals = { outgoing: [], incoming: [] };
const VOICE_ICE_SERVERS = [
  { urls: "stun:stun.cloudflare.com:3478" },
  { urls: "stun:stun.l.google.com:19302" },
];

const RPS_LABELS = {
  rock: { icon: "✊", name: "石头" },
  scissors: { icon: "✌️", name: "剪刀" },
  paper: { icon: "✋", name: "布" }
};

const COLOR_LABELS = {
  red: "红色", blue: "蓝色", green: "绿色", yellow: "黄色",
  normal: "普通格", white: "普通格"
};
const CUP_COLOR_LABELS = {
  red: "红", blue: "蓝", green: "绿", yellow: "黄",
  normal: "普通", white: "普通"
};
const COLOR_HEX = {
  red: "#e87991", blue: "#579ad7", green: "#65ae85", yellow: "#e5b94d"
};
const COLOR_TINTS = {
  red: "rgba(232, 121, 145, .16)",
  blue: "rgba(87, 154, 215, .16)",
  green: "rgba(101, 174, 133, .16)",
  yellow: "rgba(229, 185, 77, .20)",
  normal: "rgba(255, 255, 255, .86)",
  white: "rgba(255, 255, 255, .86)"
};
const EFFECT_LABELS = {
  skip_opponent_number_phase: "跳过喵",
  skip_opponent_function_phase: "冰冻喵",
  cancel_opponent_function: "否决喵",
  gain_two_number_cards: "发财喵",
  gain_two_function_cards_then_discard_one: "贪心喵",
  inspect_random_three_opponent_cards_discard_one: "过河拆喵",
  steal_random_from_recent_five_functions: "顺手牵喵",
  change_grid_to_another_color_or_normal: "变色喵",
  discard_all_number_cards_both_players: "破产喵",
  reduce_opponent_placed_cat_to_one_point: "变小喵",
  discard_card_from_any_occupied_cup: "拆迁喵",
  play_two_number_cards_this_turn: "兴奋喵"
};

function showMessage(message, isError = false) {
  $("lobbyMessage").textContent = message;
  $("lobbyMessage").style.color = isError ? "#c45d75" : "#8d9b83";
}
function showActionMessage(message, isError = false) {
  $("actionMessage").textContent = message || "";
  $("actionMessage").style.color = isError ? "#c45d75" : "#8d9b83";
}
function nickname() { return $("nickname").value.trim(); }

async function api(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "请求失败，请稍后重试");
  return data;
}

function enterRoom(data) {
  resetVoice();
  activeRoom = {
    code: data.room.code,
    playerId: data.player_id,
    token: data.player_token,
  };
  roomState = data.room;
  gameState = null;
  rpsState = null;
  rpsDismissed = false;
  rpsPendingChoice = null;
  rpsPendingRound = null;
  chatMessages = [];
  resetAnimationMemory();
  renderChat();
  const myNickname = (data.room.players || [])
    .find(player => player.player_id === data.player_id)?.nickname || nickname();
  clearSavedRooms();
  sessionStorage.setItem(
    `meow-room-${activeRoom.code}`,
    JSON.stringify({ ...activeRoom, nickname: myNickname })
  );
  $("lobby").classList.add("hidden");
  $("room").classList.remove("hidden");
  $("roomCodeDisplay").textContent = activeRoom.code;
  renderRoom(data.room);
  connectSocket();
}

function renderRoom(room) {
  roomState = room;
  syncVoiceState(room.microphone_player_ids || [], room.speaker_player_ids || []);
  const players = room.players || [];
  const first = players[0];
  const second = players[1];
  $("playerOne").textContent = first ? first.nickname : "等待中";
  $("statusOne").textContent = first ? (first.connected ? "在线" : "连接中 / 暂离") : "未连接";
  $("statusOne").classList.toggle("online", Boolean(first && first.connected));
  $("playerTwo").textContent = second ? second.nickname : "等待好友加入";
  $("statusTwo").textContent = second ? (second.connected ? "在线" : "连接中 / 暂离") : "空位";
  $("statusTwo").classList.toggle("online", Boolean(second && second.connected));

  const ready = players.length === 2;
  const isHost = Boolean(first && first.player_id === activeRoom?.playerId);
  const showRps = rpsVisible();
  $("roomTitle").textContent = room.game_started ? "正在进行喵喵对决" : (ready ? "房间已准备就绪" : "等待好友加入");
  $("readyMessage").textContent = ready
    ? (room.game_started ? "对局已经开始。" : "两位玩家已加入，房主可以开始游戏！")
    : "把邀请码发给朋友，等 TA 加入吧！";
  const rpsInProgress = Boolean(rpsState && rpsState.phase !== "idle");
  $("startGameBtn").classList.toggle("hidden", !isHost || !ready || room.game_started || rpsInProgress);
  $("startGameBtn").disabled = !players.every(p => p.connected);
  $("roomLobby").classList.toggle("hidden", showRps || Boolean(room.game_started));
  $("rpsView").classList.toggle("hidden", !showRps);
  $("gameView").classList.toggle("hidden", !room.game_started || showRps);

  if (room.game_started) {
    $("connectionBadge").textContent = "对局中";
    $("connectionBadge").classList.add("online");
  }

  updateChatAvailability();
  // 进入对局后自动收起聊天记录，把纵向空间让给棋盘和手牌；玩家可随时手动展开。
  if (room.game_started && !chatAutoCollapsed) {
    chatAutoCollapsed = true;
    setChatCollapsed(true);
  } else if (!room.game_started && chatAutoCollapsed) {
    chatAutoCollapsed = false;
    setChatCollapsed(false);
  }
}

function updateChatAvailability() {
  const players = roomState?.players || [];
  const ready = players.length === 2;
  const connected = Boolean(socket && socket.readyState === WebSocket.OPEN);
  $("chatInput").disabled = !ready;
  $("chatSendBtn").disabled = !ready || !connected;
  $("chatHint").textContent = !ready
    ? "好友加入后即可开始聊天"
    : (connected ? "实时聊天已开启" : "连接中，稍后即可发送");
}

function setChatCollapsed(collapsed) {
  const panel = document.querySelector(".chat-panel");
  const toggle = $("chatToggleBtn");
  if (!panel || !toggle) return;
  panel.classList.toggle("collapsed", collapsed);
  toggle.textContent = collapsed ? "展开" : "收起";
  toggle.setAttribute("aria-expanded", String(!collapsed));
}

function rpsVisible() {
  if (!rpsState || rpsState.phase === "idle") return false;
  if (rpsState.phase === "revealed") return !rpsDismissed;
  return Boolean(rpsState.active);
}

function rpsLabel(choice) {
  return RPS_LABELS[choice] || null;
}

function renderRps() {
  if (!rpsState || rpsState.phase === "idle") return;
  const myId = activeRoom?.playerId;
  const players = roomState?.players || [];
  const me = players.find(p => p.player_id === myId);
  const other = players.find(p => p.player_id !== myId);
  const result = rpsState.result;
  const revealed = rpsState.phase === "revealed";
  const choosing = rpsState.phase === "choosing";
  const tieNotice = choosing && Boolean(result?.tie) && result.round === rpsState.round - 1;

  if (rpsPendingRound !== rpsState.round) {
    rpsPendingChoice = null;
    rpsPendingRound = null;
  }
  if (rpsState.you_ready) rpsPendingChoice = null;
  const myChoice = revealed
    ? result?.choices?.[myId]
    : (rpsState.your_choice || rpsPendingChoice);
  const otherChoice = revealed ? result?.choices?.[other?.player_id] : null;

  $("rpsRoundLabel").textContent = `第 ${rpsState.round} 轮`;
  $("rpsSelfLabel").textContent = me?.nickname || "你";
  $("rpsOpponentLabel").textContent = other?.nickname || "对手";

  const selfLabel = rpsLabel(myChoice);
  $("rpsSelfChoice").textContent = selfLabel ? selfLabel.icon : "?";
  $("rpsSelfStatus").textContent = selfLabel
    ? (revealed ? selfLabel.name : "已锁定，等待对手")
    : "请选择";
  $("rpsSelfStatus").classList.toggle("locked", Boolean(selfLabel));

  const otherLabel = rpsLabel(otherChoice);
  $("rpsOpponentChoice").textContent = otherLabel ? otherLabel.icon : "?";
  $("rpsOpponentStatus").textContent = otherLabel
    ? otherLabel.name
    : (rpsState.opponent_ready ? "已出拳（隐藏）" : "等待选择");
  $("rpsOpponentStatus").classList.toggle(
    "locked",
    Boolean(otherLabel) || Boolean(rpsState.opponent_ready)
  );

  const locked = Boolean(selfLabel) && !revealed;
  document.querySelectorAll(".rps-btn").forEach(button => {
    button.disabled = locked || revealed;
    button.classList.toggle("picked", button.dataset.choice === myChoice);
  });

  $("rpsHint").textContent = revealed
    ? "判定完成，双方会收到相同的先手结果。"
    : tieNotice
      ? `第 ${result.round} 轮平局，清空选择后重新来过！`
      : (locked
        ? "已锁定，等待对手出拳…"
        : "选好手势，双方出拳后揭晓结果。");

  renderRpsResult(revealed ? result : null, me, other);
}

function renderRpsResult(result, me, other) {
  const panel = $("rpsResult");
  panel.replaceChildren();
  if (!result || result.tie) {
    panel.classList.add("hidden");
    return;
  }
  panel.classList.remove("hidden");
  const winnerId = result.first_player_id;
  const winnerName = result.names?.[winnerId] || "获胜者";
  const isWinner = winnerId === activeRoom?.playerId;
  const title = document.createElement("strong");
  title.textContent = isWinner ? "🏆 你赢得了先手！" : `🏆 ${winnerName} 获得先手`;
  const desc = document.createElement("span");
  const myChoice = rpsLabel(result.choices?.[me?.player_id]);
  const otherChoice = rpsLabel(result.choices?.[other?.player_id]);
  desc.textContent = `你出${myChoice?.name || "?"}，对手出${otherChoice?.name || "?"}。先手 1 张功能牌 + 2 张数字牌，后手 1 张功能牌 + 3 张数字牌。`;
  const button = document.createElement("button");
  button.className = "primary-btn";
  button.textContent = "进入对局";
  button.addEventListener("click", () => {
    rpsDismissed = true;
    renderRoom(roomState);
    if (gameState) renderGame();
  });
  panel.append(title, desc, button);
}

function renderChat() {
  const container = $("chatMessages");
  if (!container) return;
  container.replaceChildren();
  if (!chatMessages.length) {
    const empty = document.createElement("p");
    empty.className = "chat-empty";
    empty.textContent = "还没有消息，打个招呼吧～";
    container.append(empty);
    return;
  }
  chatMessages.forEach(item => {
    const row = document.createElement("div");
    const isSystem = Boolean(item.is_system);
    const isSelf = !isSystem && Boolean(activeRoom) && item.sender_id === activeRoom.playerId;
    row.className = "chat-message" + (isSystem ? " system" : (isSelf ? " self" : ""));
    if (isSystem) {
      row.textContent = `${item.time || ""} ${item.text || ""}`;
      container.append(row);
      return;
    }
    const meta = document.createElement("div");
    meta.className = "chat-meta";
    const name = document.createElement("strong");
    name.textContent = isSelf ? `${item.nickname || "我"}（我）` : (item.nickname || "对手");
    const time = document.createElement("span");
    time.textContent = item.time || "";
    meta.append(name, time);
    const bubble = document.createElement("div");
    bubble.className = "chat-bubble";
    bubble.textContent = item.text || "";
    row.append(meta, bubble);
    container.append(row);
  });
  container.scrollTop = container.scrollHeight;
}

function setChatHistory(history) {
  if (!Array.isArray(history)) return;
  chatMessages = history.slice(-100);
  renderChat();
}

function appendChatMessage(message) {
  if (!message || !message.id) return;
  if (chatMessages.some(item => item.id === message.id)) return;
  chatMessages.push(message);
  if (chatMessages.length > 100) chatMessages.shift();
  renderChat();
}

function voiceOpponentId() {
  return roomState?.players?.find(player => player.player_id !== activeRoom?.playerId)?.player_id;
}

function voiceDirectionState(direction) {
  return direction === "outgoing" ? voiceOutgoing : voiceIncoming;
}

function isVoicePeerCurrent(state) {
  return Boolean(
    state && state.session === voiceSession &&
    voiceDirectionState(state.direction) === state &&
    state.peer === voiceDirectionState(state.direction)?.peer
  );
}

function setVoiceDirectionError(direction, message) {
  if (direction === "outgoing") voiceMicError = message;
  else voiceSpeakerError = message;
}

function voiceDirectionReady(direction) {
  const myId = activeRoom?.playerId;
  const opponentId = voiceOpponentId();
  if (
    !myId || !opponentId || (roomState?.players || []).length !== 2 ||
    !socket || socket.readyState !== WebSocket.OPEN
  ) return false;
  const myMicrophoneOn = voiceMicrophoneIds.includes(myId);
  const mySpeakerOn = voiceSpeakerIds.includes(myId);
  const opponentMicrophoneOn = voiceMicrophoneIds.includes(opponentId);
  const opponentSpeakerOn = voiceSpeakerIds.includes(opponentId);
  if (direction === "outgoing") {
    return Boolean(
      voiceStream && voiceMicRequested && voiceMicAcknowledged &&
      myMicrophoneOn && opponentSpeakerOn
    );
  }
  return Boolean(
    voiceSpeakerRequested && voiceSpeakerAcknowledged &&
    opponentMicrophoneOn && mySpeakerOn
  );
}

function renderVoice() {
  const players = roomState?.players || [];
  const ready = players.length === 2;
  const opponentId = voiceOpponentId();
  const socketOpen = Boolean(socket && socket.readyState === WebSocket.OPEN);
  const opponentMicrophoneOn = Boolean(opponentId && voiceMicrophoneIds.includes(opponentId));
  const opponentSpeakerOn = Boolean(opponentId && voiceSpeakerIds.includes(opponentId));
  const micActive = Boolean(voiceMicStarting || voiceMicRequested || voiceStream || voiceMicAcknowledged);
  const speakerActive = Boolean(voiceSpeakerRequested || voiceSpeakerAcknowledged || voiceIncoming);
  const outgoingConnected = Boolean(voiceOutgoing?.peer.connectionState === "connected");
  const incomingConnected = Boolean(voiceIncoming?.peer.connectionState === "connected");

  const connectionText = (state, connectedText, waitingText) => {
    const connectionState = state?.peer.connectionState;
    if (connectionState === "connected") return connectedText;
    if (connectionState === "disconnected") return "连接中断，正在恢复…";
    if (connectionState === "failed" || connectionState === "closed") return "连接失败，请关闭后重试";
    return waitingText;
  };

  let micStatus = "未开启";
  if (voiceMicStarting) micStatus = "正在请求麦克风权限…";
  else if (micActive && !voiceMicAcknowledged) micStatus = "麦克风已采集，等待房间确认…";
  else if (micActive && !opponentSpeakerOn) micStatus = "话筒已开启 · 等待对方开听筒";
  else if (micActive) {
    micStatus = connectionText(voiceOutgoing, "正在向对方输出语音", "正在连接对方听筒…");
  }

  let speakerStatus = opponentMicrophoneOn ? "对方已开话筒 · 听筒未开启" : "未开启";
  if (speakerActive && !voiceSpeakerAcknowledged) speakerStatus = "正在等待房间确认…";
  else if (speakerActive && !opponentMicrophoneOn) speakerStatus = "听筒已开启 · 等待对方开话筒";
  else if (speakerActive) {
    speakerStatus = connectionText(
      voiceIncoming,
      $("voiceRemoteAudio").srcObject ? "正在接收对方语音" : "已连接 · 等待对方音频",
      "正在连接对方话筒…"
    );
  }
  if (!ready && !micActive) micStatus = "等待好友加入";
  if (!ready && !speakerActive) speakerStatus = "等待好友加入";

  let status = voiceNotice;
  if (!status) {
    if (!ready) status = "好友加入后可开启话筒和听筒";
    else if (outgoingConnected && incomingConnected) status = "双向语音已连接";
    else if (outgoingConnected) status = "正在向对方输出语音";
    else if (incomingConnected) status = "正在接收对方语音";
    else if (!window.isSecureContext) status = "请通过安全连接打开游戏，再开启话筒";
    else status = "点话筒说话、点听筒收听，可独立开启";
  }
  const voiceError = voiceMicError || voiceSpeakerError;
  $("voiceHint").textContent = voiceError || status;
  $("voiceHint").classList.toggle("error", Boolean(voiceError));
  $("voiceHint").classList.toggle("connected", !voiceError && (outgoingConnected || incomingConnected));

  updateVoiceButton($("voiceMicBtn"), micActive, `话筒：${micStatus}`, !micActive && (!ready || !socketOpen));
  updateVoiceButton($("voiceSpeakerBtn"), speakerActive, `听筒：${speakerStatus}`, !speakerActive && (!ready || !socketOpen));
}

function updateVoiceButton(button, active, label, disabled) {
  button.title = label;
  button.setAttribute("aria-label", label);
  button.classList.toggle("active", active);
  button.setAttribute("aria-pressed", String(active));
  button.disabled = disabled;
}

function clearVoiceRemoteAudio() {
  const audio = $("voiceRemoteAudio");
  const stream = audio.srcObject;
  audio.pause();
  audio.srcObject = null;
  if (stream) stream.getTracks().forEach(track => track.stop());
  $("voicePlayBtn").classList.add("hidden");
}

function closeVoicePeer(direction) {
  const state = voiceDirectionState(direction);
  if (direction === "outgoing") voiceOutgoing = null;
  else voiceIncoming = null;
  voiceDeferredSignals[direction] = [];
  if (state) {
    state.peer.onicecandidate = null;
    state.peer.ontrack = null;
    state.peer.onconnectionstatechange = null;
    state.peer.close();
  }
  if (direction === "incoming") {
    clearVoiceRemoteAudio();
    if (voiceSpeakerError.includes("自动播放")) voiceSpeakerError = "";
  }
}

function resetVoice(message = "") {
  voiceSession += 1;
  voiceMicSession += 1;
  voiceMicStarting = false;
  voiceMicRequested = false;
  voiceMicAcknowledged = false;
  voiceSpeakerRequested = false;
  voiceSpeakerAcknowledged = false;
  if (voiceStream) voiceStream.getTracks().forEach(track => track.stop());
  voiceStream = null;
  closeVoicePeer("outgoing");
  closeVoicePeer("incoming");
  voiceMicrophoneIds = [];
  voiceSpeakerIds = [];
  voiceDeferredSignals = { outgoing: [], incoming: [] };
  voiceMicError = "";
  voiceSpeakerError = "";
  voiceNotice = message;
  renderVoice();
}

function sendVoiceOff(ws, type) {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  try { ws.send(JSON.stringify({ type })); } catch { /* 断线清理由服务端完成 */ }
}

function stopVoice(notify = true, message = "话筒和听筒已关闭") {
  const ws = socket;
  if (notify) {
    if (voiceMicRequested || voiceMicAcknowledged) sendVoiceOff(ws, "voice_mic_off");
    if (voiceSpeakerRequested || voiceSpeakerAcknowledged) sendVoiceOff(ws, "voice_speaker_off");
  }
  resetVoice(message);
}

function stopMicrophone(notify = true, message = "") {
  const shouldNotify = notify && (voiceMicRequested || voiceMicAcknowledged);
  const ws = socket;
  voiceMicSession += 1;
  voiceMicStarting = false;
  voiceMicRequested = false;
  voiceMicAcknowledged = false;
  if (shouldNotify) sendVoiceOff(ws, "voice_mic_off");
  if (voiceStream) voiceStream.getTracks().forEach(track => track.stop());
  voiceStream = null;
  closeVoicePeer("outgoing");
  const myId = activeRoom?.playerId;
  voiceMicrophoneIds = voiceMicrophoneIds.filter(id => id !== myId);
  voiceMicError = message;
  voiceNotice = "";
  renderVoice();
}

function stopSpeaker(notify = true, message = "") {
  const shouldNotify = notify && (voiceSpeakerRequested || voiceSpeakerAcknowledged);
  const ws = socket;
  voiceSpeakerRequested = false;
  voiceSpeakerAcknowledged = false;
  if (shouldNotify) sendVoiceOff(ws, "voice_speaker_off");
  closeVoicePeer("incoming");
  const myId = activeRoom?.playerId;
  voiceSpeakerIds = voiceSpeakerIds.filter(id => id !== myId);
  voiceSpeakerError = message;
  voiceNotice = "";
  renderVoice();
}

async function startMicrophone() {
  if (voiceMicStarting || voiceMicRequested) return;
  voiceNotice = "";
  if ((roomState?.players || []).length !== 2) {
    voiceMicError = "需要两名玩家加入后才能开启话筒";
    renderVoice();
    return;
  }
  if (!window.isSecureContext) {
    voiceMicError = "请通过安全连接打开游戏，再开启话筒";
    renderVoice();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection) {
    voiceMicError = "当前浏览器不支持语音通话，请使用新版浏览器";
    renderVoice();
    return;
  }
  if (!socket || socket.readyState !== WebSocket.OPEN) {
    voiceMicError = "房间连接尚未建立，请稍后重试";
    renderVoice();
    return;
  }

  const session = ++voiceMicSession;
  const room = activeRoom;
  const ws = socket;
  voiceMicStarting = true;
  voiceMicError = "";
  renderVoice();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      video: false,
    });
  } catch (error) {
    if (session !== voiceMicSession) return;
    voiceMicStarting = false;
    if (error?.name === "NotAllowedError" || error?.name === "SecurityError") {
      voiceMicError = "未获得麦克风权限，请在浏览器中允许后重试";
    } else if (error?.name === "NotFoundError" || error?.name === "DevicesNotFoundError") {
      voiceMicError = "没有找到可用的麦克风";
    } else if (error?.name === "NotReadableError" || error?.name === "TrackStartError") {
      voiceMicError = "麦克风无法读取，可能被其他应用占用";
    } else {
      voiceMicError = "麦克风开启失败，请检查设备后重试";
    }
    renderVoice();
    return;
  }

  if (session !== voiceMicSession || activeRoom !== room || socket !== ws || ws.readyState !== WebSocket.OPEN) {
    stream.getTracks().forEach(track => track.stop());
    return;
  }
  if ((roomState?.players || []).length !== 2) {
    stream.getTracks().forEach(track => track.stop());
    voiceMicStarting = false;
    voiceMicError = "需要两名玩家加入后才能开启话筒";
    renderVoice();
    return;
  }

  voiceStream = stream;
  voiceMicStarting = false;
  voiceMicRequested = true;
  voiceMicAcknowledged = false;
  stream.getAudioTracks().forEach(track => {
    track.addEventListener("ended", () => {
      if (session === voiceMicSession) stopMicrophone(true, "麦克风已断开，请重新开启话筒");
    });
  });
  try {
    ws.send(JSON.stringify({ type: "voice_mic_on" }));
  } catch {
    stopMicrophone(false, "话筒开启失败，请检查连接后重试");
    return;
  }
  syncVoiceState(voiceMicrophoneIds, voiceSpeakerIds);
}

function startSpeaker() {
  if (voiceSpeakerRequested) return;
  voiceNotice = "";
  if ((roomState?.players || []).length !== 2) {
    voiceSpeakerError = "需要两名玩家加入后才能开启听筒";
    renderVoice();
    return;
  }
  if (!socket || socket.readyState !== WebSocket.OPEN) {
    voiceSpeakerError = "房间连接尚未建立，请稍后重试";
    renderVoice();
    return;
  }
  const ws = socket;
  voiceSpeakerRequested = true;
  voiceSpeakerAcknowledged = false;
  voiceSpeakerError = "";
  try {
    ws.send(JSON.stringify({ type: "voice_speaker_on" }));
  } catch {
    stopSpeaker(false, "听筒开启失败，请检查连接后重试");
    return;
  }
  syncVoiceState(voiceMicrophoneIds, voiceSpeakerIds);
}

async function playRemoteVoice() {
  const audio = $("voiceRemoteAudio");
  const stream = audio.srcObject;
  const state = voiceIncoming;
  if (!stream) return;
  try {
    await audio.play();
    if (audio.srcObject !== stream || (state && !isVoicePeerCurrent(state))) return;
    $("voicePlayBtn").classList.add("hidden");
    if (voiceSpeakerError.includes("自动播放")) voiceSpeakerError = "";
    renderVoice();
  } catch {
    if (audio.srcObject !== stream || (state && !isVoicePeerCurrent(state))) return;
    $("voicePlayBtn").classList.remove("hidden");
    voiceSpeakerError = "浏览器阻止了自动播放，请点击“播放对方语音”";
    renderVoice();
  }
}

function sendVoiceSignal(state, signal) {
  if (
    !isVoicePeerCurrent(state) || state.socket !== socket ||
    state.socket.readyState !== WebSocket.OPEN || !voiceDirectionReady(state.direction)
  ) return false;
  try {
    state.socket.send(JSON.stringify({
      type: "voice_signal",
      stream_sender_id: state.streamSenderId,
      signal,
    }));
    return true;
  } catch {
    setVoiceDirectionError(state.direction, "语音信令发送失败，请检查连接后重试");
    renderVoice();
    return false;
  }
}

function ensureVoicePeer(direction) {
  const existing = voiceDirectionState(direction);
  if (existing) return existing;
  if (!voiceDirectionReady(direction)) return null;
  if (!window.RTCPeerConnection) {
    setVoiceDirectionError(direction, "当前浏览器不支持语音通话，请使用新版浏览器");
    renderVoice();
    return null;
  }

  let peer;
  try {
    peer = new RTCPeerConnection({ iceServers: VOICE_ICE_SERVERS });
  } catch {
    setVoiceDirectionError(direction, "无法创建语音连接，请关闭后重试");
    renderVoice();
    return null;
  }
  const state = {
    direction,
    peer,
    session: voiceSession,
    socket,
    streamSenderId: direction === "outgoing" ? activeRoom.playerId : voiceOpponentId(),
    pendingCandidates: [],
    remoteDescriptionReady: false,
    offerStarted: false,
    offerReceived: false,
    answerReceived: false,
    signalQueue: Promise.resolve(),
  };
  if (direction === "outgoing") voiceOutgoing = state;
  else voiceIncoming = state;

  try {
    if (direction === "outgoing") {
      voiceStream.getAudioTracks().forEach(track => {
        peer.addTransceiver(track, { direction: "sendonly", streams: [voiceStream] });
      });
    } else {
      peer.addTransceiver("audio", { direction: "recvonly" });
    }
  } catch {
    closeVoicePeer(direction);
    setVoiceDirectionError(direction, "无法配置语音音频通道，请关闭后重试");
    renderVoice();
    return null;
  }

  peer.onicecandidate = event => {
    if (!isVoicePeerCurrent(state) || !event.candidate) return;
    const signal = typeof event.candidate.toJSON === "function"
      ? event.candidate.toJSON()
      : {
        candidate: event.candidate.candidate,
        sdpMid: event.candidate.sdpMid,
        sdpMLineIndex: event.candidate.sdpMLineIndex,
        usernameFragment: event.candidate.usernameFragment,
      };
    sendVoiceSignal(state, signal);
  };
  peer.ontrack = event => {
    if (direction !== "incoming" || !isVoicePeerCurrent(state)) return;
    const audio = $("voiceRemoteAudio");
    audio.srcObject = event.streams[0] || new MediaStream([event.track]);
    voiceSpeakerError = "";
    $("voicePlayBtn").classList.add("hidden");
    void playRemoteVoice();
  };
  peer.onconnectionstatechange = () => {
    if (!isVoicePeerCurrent(state)) return;
    if (peer.connectionState === "connected") setVoiceDirectionError(direction, "");
    renderVoice();
  };
  return state;
}

async function createVoiceOffer() {
  const state = voiceOutgoing;
  if (!state || !isVoicePeerCurrent(state) || state.offerStarted || !voiceDirectionReady("outgoing")) return;
  const peer = state.peer;
  if (peer.signalingState !== "stable") return;
  state.offerStarted = true;
  renderVoice();
  try {
    const offer = await peer.createOffer();
    if (!isVoicePeerCurrent(state)) return;
    await peer.setLocalDescription(offer);
    if (!isVoicePeerCurrent(state)) return;
    sendVoiceSignal(state, { type: peer.localDescription.type, sdp: peer.localDescription.sdp });
  } catch {
    if (isVoicePeerCurrent(state)) {
      voiceMicError = "语音协商失败，请关闭话筒后重试";
      renderVoice();
    }
  }
}

async function flushVoiceCandidates(state) {
  const candidates = state.pendingCandidates.splice(0);
  for (const candidate of candidates) {
    await state.peer.addIceCandidate(candidate);
    if (!isVoicePeerCurrent(state)) return false;
  }
  state.remoteDescriptionReady = true;
  return true;
}

async function processVoiceSignal(state, data) {
  if (!isVoicePeerCurrent(state)) return;
  if (!voiceDirectionReady(state.direction)) {
    deferVoiceSignal(state.direction, data);
    return;
  }
  const peer = state.peer;
  const signal = data.signal;
  if (signal.type === "answer") {
    if (
      state.direction !== "outgoing" || !state.offerStarted || state.answerReceived ||
      peer.signalingState !== "have-local-offer"
    ) return;
    state.answerReceived = true;
    state.remoteDescriptionReady = false;
    await peer.setRemoteDescription(signal);
    if (!isVoicePeerCurrent(state)) return;
    if (!await flushVoiceCandidates(state)) return;
    renderVoice();
    return;
  }
  if (signal.type === "offer") {
    if (state.direction !== "incoming" || state.offerReceived || peer.signalingState !== "stable") return;
    state.offerReceived = true;
    state.remoteDescriptionReady = false;
    await peer.setRemoteDescription(signal);
    if (!isVoicePeerCurrent(state)) return;
    if (!await flushVoiceCandidates(state)) return;
    const answer = await peer.createAnswer();
    if (!isVoicePeerCurrent(state)) return;
    await peer.setLocalDescription(answer);
    if (!isVoicePeerCurrent(state)) return;
    sendVoiceSignal(state, { type: peer.localDescription.type, sdp: peer.localDescription.sdp });
    renderVoice();
    return;
  }
  if (typeof signal.candidate === "string") {
    if (!state.remoteDescriptionReady) {
      if (state.pendingCandidates.length < 100) state.pendingCandidates.push(signal);
    } else {
      await peer.addIceCandidate(signal);
      if (isVoicePeerCurrent(state)) renderVoice();
    }
  }
}

function deferVoiceSignal(direction, data) {
  const queue = voiceDeferredSignals[direction];
  if (queue.length < 100) queue.push(data);
}

function handleVoiceSignal(data) {
  const myId = activeRoom?.playerId;
  const opponentId = voiceOpponentId();
  if (!myId || !opponentId || data.sender_id !== opponentId) return;
  if (data.stream_sender_id !== myId && data.stream_sender_id !== opponentId) return;
  const signal = data.signal;
  if (!signal || typeof signal !== "object" || Array.isArray(signal)) return;
  const direction = data.stream_sender_id === myId ? "outgoing" : "incoming";
  if (direction === "outgoing" && (!voiceMicRequested || !voiceStream)) return;
  if (direction === "incoming" && !voiceSpeakerRequested) return;
  if (direction === "outgoing" && signal.type === "offer") return;
  if (direction === "incoming" && signal.type === "answer") return;
  if (!voiceDirectionReady(direction)) {
    deferVoiceSignal(direction, data);
    return;
  }
  const state = ensureVoicePeer(direction);
  if (!state) return;
  state.signalQueue = state.signalQueue
    .then(() => processVoiceSignal(state, data))
    .catch(() => {
      if (!isVoicePeerCurrent(state)) return;
      setVoiceDirectionError(
        direction,
        direction === "outgoing" ? "语音协商失败，请关闭话筒后重试" : "语音协商失败，请关闭听筒后重试"
      );
      renderVoice();
    });
}

function syncVoiceState(microphoneIds, speakerIds) {
  if (!activeRoom) return;
  const players = roomState?.players || [];
  const validIds = new Set(players.map(player => player.player_id));
  const normalize = ids => {
    const selected = new Set(Array.isArray(ids) ? ids.filter(id => validIds.has(id)) : []);
    return players.map(player => player.player_id).filter(id => selected.has(id));
  };
  voiceMicrophoneIds = normalize(microphoneIds);
  voiceSpeakerIds = normalize(speakerIds);
  const myId = activeRoom.playerId;
  voiceMicAcknowledged = voiceMicRequested && voiceMicrophoneIds.includes(myId);
  voiceSpeakerAcknowledged = voiceSpeakerRequested && voiceSpeakerIds.includes(myId);

  if (!voiceDirectionReady("outgoing") && voiceOutgoing) {
    closeVoicePeer("outgoing");
    voiceMicError = "";
  }
  if (!voiceDirectionReady("incoming") && voiceIncoming) {
    closeVoicePeer("incoming");
    voiceSpeakerError = "";
  }
  if (voiceDirectionReady("outgoing")) {
    ensureVoicePeer("outgoing");
    void createVoiceOffer();
  }
  if (voiceDirectionReady("incoming")) ensureVoicePeer("incoming");

  ["outgoing", "incoming"].forEach(direction => {
    if (!voiceDirectionReady(direction)) return;
    const deferred = voiceDeferredSignals[direction];
    voiceDeferredSignals[direction] = [];
    deferred.forEach(data => handleVoiceSignal(data));
  });
  renderVoice();
}

function connectSocket() {
  if (!activeRoom) return;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${protocol}//${location.host}/ws/${activeRoom.code}?token=${encodeURIComponent(activeRoom.token)}`);
  socket = ws;

  ws.addEventListener("open", () => {
    if (socket !== ws) return;
    $("connectionBadge").textContent = "已连接";
    $("connectionBadge").classList.add("online");
    updateChatAvailability();
    renderVoice();
    ws.send(JSON.stringify({ type: "ping" }));
  });
  ws.addEventListener("message", (event) => {
    if (socket !== ws) return;
    let data;
    try { data = JSON.parse(event.data); } catch { return; }
    if (data.type === "room_state") {
      if (data.rps !== undefined) rpsState = data.rps;
      if (data.room && !data.room.game_started) {
        // 对局已重置（新开一局或再来一局）：清空上一局残留，回到猜拳界面。
        gameState = null;
        selectedNumberCardId = null;
        pendingTargetCard = null;
        rpsPendingChoice = null;
        rpsPendingRound = null;
        rpsDismissed = false;
        resetAnimationMemory();
      }
      renderRoom(data.room);
      renderRps();
      setChatHistory(data.chat);
    }
    if (data.type === "game_state") {
      if (data.rps !== undefined) rpsState = data.rps;
      if (data.room) renderRoom(data.room);
      gameState = data.game;
      events = data.events || events;
      setChatHistory(data.chat);
      renderRps();
      if (gameState) renderGame();
    }
    if (data.type === "voice_signal") {
      void handleVoiceSignal(data);
      return;
    }
    if (data.type === "chat_message") appendChatMessage(data.message);
    if (data.type === "chat_error") showActionMessage(data.message, true);
    if (data.type === "action_error" && data.action?.startsWith("voice_")) {
      voiceNotice = "";
      if (data.action === "voice_mic_on") {
        stopMicrophone(false, data.message || "话筒开启失败");
      } else if (data.action === "voice_speaker_on") {
        stopSpeaker(false, data.message || "听筒开启失败");
      } else if (data.action === "voice_mic_off") {
        voiceMicError = data.message || "话筒关闭失败";
        renderVoice();
      } else if (data.action === "voice_speaker_off") {
        voiceSpeakerError = data.message || "听筒关闭失败";
        renderVoice();
      } else if (data.action === "voice_signal") {
        if (data.stream_sender_id === activeRoom?.playerId) voiceMicError = data.message || "语音信令发送失败";
        else if (data.stream_sender_id === voiceOpponentId()) voiceSpeakerError = data.message || "语音信令发送失败";
        else voiceNotice = data.message || "语音信令发送失败";
        renderVoice();
      }
      return;
    }
    if (data.type === "action_error") {
      rpsPendingChoice = null;
      rpsPendingRound = null;
      pendingTargetCard = null;
      renderRps();
      if (gameState) renderGame();
      showActionMessage(data.message, true);
    }
    if (data.type === "action_result") showActionMessage("");
  });
  ws.addEventListener("close", () => {
    if (socket !== ws || !activeRoom) return;
    resetVoice("连接中断，话筒与听筒已关闭；重连后需重新开启");
    $("connectionBadge").textContent = "连接中断，正在重连…";
    $("connectionBadge").classList.remove("online");
    updateChatAvailability();
    reconnectTimer = setTimeout(() => {
      if (activeRoom) connectSocket();
    }, 2200);
  });
  ws.addEventListener("error", () => {
    $("connectionBadge").textContent = "连接异常";
  });
}

function sendAction(type, extra = {}) {
  if (!socket || socket.readyState !== WebSocket.OPEN) {
    showActionMessage("连接尚未建立，请稍后重试", true);
    return;
  }
  socket.send(JSON.stringify({ type, ...extra }));
}

function currentPlayer() {
  return gameState?.players?.find(p => p.player_id === gameState.current_player_id);
}
function opponentPlayer() {
  return gameState?.players?.find(p => p.player_id !== gameState.your_player_id);
}
function isMyTurn() {
  return Boolean(gameState && gameState.current_player_id === gameState.your_player_id);
}
function myHand() { return gameState?.your_hand || []; }

function cupPoints(cup) {
  if (!cup.placed_card) return 0;
  if (cup.score_override !== null && cup.score_override !== undefined) return cup.score_override;
  const card = cup.placed_card;
  const value = card.value || 0;
  const gridColor = cup.color === "white" ? "normal" : cup.color;
  if (gridColor === "normal") return value;
  if (gridColor === card.color) return value * 2;
  return 0;
}

function renderGame() {
  if (!gameState) return;
  const me = gameState.players.find(p => p.player_id === gameState.your_player_id);
  const other = opponentPlayer();
  const active = currentPlayer();
  const myTurn = isMyTurn();
  const phase = gameState.phase;
  const waitingVeto = gameState.pending_action?.target_id === gameState.your_player_id;
  const myChoice = gameState.your_pending_choice;

  if (pendingTargetCard && (!myTurn || phase !== "function" ||
      gameState.pending_action || myChoice || gameState.game_over)) {
    pendingTargetCard = null;
  }

  $("turnLabel").textContent = gameState.game_over
    ? "本局已结束"
    : (myTurn ? "轮到你行动" : `等待 ${active?.nickname || "对手"} 行动`);
  $("phaseBadge").textContent = phase === "function" ? "功能牌阶段" :
    phase === "number" ? "数字牌阶段" : "对局结束";
  $("opponentName").textContent = other?.nickname || "对手";
  $("opponentMeta").textContent = `手牌 ${gameState.opponent_hand_count ?? 0} 张`;
  $("selfName").textContent = me?.nickname || "你";
  $("selfMeta").textContent = `手牌 ${myHand().length} / 10 张`;
  $("handCount").textContent = `${myHand().length} 张`;
  $("opponentScore").textContent = gameState.scores?.[other?.player_id] ?? 0;
  $("selfScore").textContent = gameState.scores?.[gameState.your_player_id] ?? 0;
  $("numberDeckCount").textContent = gameState.number_deck_count ?? 0;
  $("functionDeckCount").textContent = gameState.function_deck_count ?? 0;
  $("discardCount").textContent = gameState.discard_count ?? 0;
  $("burnedCount").textContent = gameState.burned_count ?? 0;

  updateHandHint();

  renderBoard();
  renderHand();
  renderPendingPanel();
  renderEventLog();
  animateFunctionPlay();

  const canAct = myTurn && !gameState.game_over && !gameState.pending_action && !myChoice;
  $("endFunctionBtn").classList.toggle("hidden", !(canAct && phase === "function"));
  $("endFunctionBtn").disabled = !canAct || phase !== "function";
  $("drawBtn").disabled = !(canAct && phase === "number");
  $("drawBtn").textContent = "摸一张数字牌并结束回合";

  $("endGameBtn").classList.toggle("hidden", gameState.game_over);
  $("endGameBtn").disabled = Boolean(gameState.pending_action || gameState.pending_choice);
  $("endGameHint").textContent = gameState.game_over
    ? ""
    : "结束游戏会立即判负，对手获胜";

  if (gameState.game_over) {
    const winner = gameState.winner_id
      ? gameState.players.find(p => p.player_id === gameState.winner_id)?.nickname
      : null;
    $("gameOverPanel").classList.remove("hidden");
    $("gameOverText").textContent = winner
      ? `🏆 ${winner} 获胜！最终得分：${gameState.scores?.[gameState.players[0].player_id] ?? 0} : ${gameState.scores?.[gameState.players[1].player_id] ?? 0}`
      : `本局平局！最终得分：${gameState.scores?.[gameState.players[0].player_id] ?? 0} : ${gameState.scores?.[gameState.players[1].player_id] ?? 0}`;
    const allConnected = (roomState?.players || []).every(p => p.connected);
    $("playAgainBtn").disabled = !allConnected;
    $("playAgainHint").textContent = allConnected
      ? "双方将回到猜拳，重新决定先手"
      : "等待对方重新连接后才能再来一局";
  } else {
    $("gameOverPanel").classList.add("hidden");
  }
}

function renderBoard() {
  const board = $("cupBoard");
  const meta = gameState.board || {};
  const gridSize = meta.grid_size || 3;
  const centerSlot = Number.isInteger(meta.center_slot) ? meta.center_slot : 4;
  const cupSlots = Array.isArray(meta.cup_slots) && meta.cup_slots.length
    ? meta.cup_slots
    : [0, 1, 2, 3, 5, 6, 7, 8];
  const cups = gameState.cups || [];
  const selectedCard = myHand().find(card => card.instance_id === selectedNumberCardId) || null;
  const cupBySlot = new Map();
  cups.forEach((cup, position) => {
    const slot = Number.isInteger(cup.slot) ? cup.slot : cupSlots[position];
    cupBySlot.set(slot, cup);
  });

  const cells = [];
  for (let slot = 0; slot < gridSize * gridSize; slot += 1) {
    if (slot === centerSlot) {
      cells.push(createDealArea());
      continue;
    }
    const cup = cupBySlot.get(slot);
    cells.push(cup ? createCupCell(cup, selectedCard) : createEmptyCupSlot());
  }
  board.style.gridTemplateColumns = `repeat(${gridSize}, minmax(0, 1fr))`;
  board.replaceChildren(...cells);
}

function createDealArea() {
  const center = document.createElement("div");
  center.className = "deal-area";
  center.append(
    createDeckPile("number", "数字", gameState.number_deck_count ?? 0),
    createDeckPile("function", "功能", gameState.function_deck_count ?? 0)
  );
  return center;
}

function createDeckPile(kind, label, count) {
  const pile = document.createElement("div");
  pile.className = "deck-pile";
  pile.id = kind === "function" ? "functionPile" : "numberPile";
  const stack = document.createElement("div");
  stack.className = `deck-stack ${kind === "function" ? "function-stack" : "number-stack"}`;
  const countEl = document.createElement("strong");
  countEl.className = "deck-count";
  countEl.textContent = count;
  const labelEl = document.createElement("span");
  labelEl.className = "deck-label";
  labelEl.textContent = label;
  pile.append(stack, countEl, labelEl);
  return pile;
}

function reduceMotion() {
  return Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

function resetAnimationMemory() {
  lastHandIds = new Set();
  lastFunctionKey = null;
  initialDealAnimated = false;
}

function flyDealCard(kind, targetEl) {
  const pile = $(kind === "function" ? "functionPile" : "numberPile");
  const layer = $("fxLayer");
  if (!pile || !targetEl || !layer) return;
  const from = pile.getBoundingClientRect();
  const to = targetEl.getBoundingClientRect();
  const width = 52;
  const height = 72;
  const el = document.createElement("div");
  el.className = `fx-card fx-back ${kind === "function" ? "fx-function" : "fx-number"}`;
  el.style.width = `${width}px`;
  el.style.height = `${height}px`;
  el.style.left = `${from.left + from.width / 2 - width / 2}px`;
  el.style.top = `${from.top + from.height / 2 - height / 2}px`;
  layer.append(el);
  const dx = to.left + to.width / 2 - (from.left + from.width / 2);
  const dy = to.top + to.height / 2 - (from.top + from.height / 2);
  requestAnimationFrame(() => {
    el.style.transform = `translate(${dx}px, ${dy}px) rotate(6deg)`;
    el.style.opacity = "0.25";
  });
  window.setTimeout(() => el.remove(), 470);
}

function showFunctionFocus(card, fromRect, boardRect) {
  const layer = $("fxLayer");
  if (!layer || !card) return;
  const width = 64;
  const height = 88;
  const el = document.createElement("div");
  el.className = "fx-card fx-function focus-card";
  el.style.width = `${width}px`;
  el.style.height = `${height}px`;
  el.style.left = `${fromRect.left + fromRect.width / 2 - width / 2}px`;
  el.style.top = `${fromRect.top + fromRect.height / 2 - height / 2}px`;
  const icon = document.createElement("span");
  icon.className = "fx-icon";
  icon.textContent = "🐾";
  const name = document.createElement("span");
  name.className = "fx-name";
  name.textContent = card.name || "功能牌";
  el.append(icon, name);
  layer.append(el);

  const dx = boardRect.left + boardRect.width / 2 - (fromRect.left + fromRect.width / 2);
  const dy = boardRect.top + boardRect.height / 2 - (fromRect.top + fromRect.height / 2);
  requestAnimationFrame(() => {
    el.style.transform = `translate(${dx}px, ${dy}px) scale(2.2)`;
  });
  window.setTimeout(() => el.classList.add("fading"), 1000);
  window.setTimeout(() => el.remove(), 1450);
}

function createEmptyCupSlot() {
  const placeholder = document.createElement("div");
  placeholder.className = "cup-slot empty-slot";
  return placeholder;
}

function needsGridTarget(card) {
  return Boolean(card) && [
    "change_grid_to_another_color_or_normal",
    "reduce_opponent_placed_cat_to_one_point",
    "discard_card_from_any_occupied_cup"
  ].includes(card.effect_key);
}

function targetMode() {
  if (!pendingTargetCard) return null;
  const key = pendingTargetCard.effect_key;
  if (key === "change_grid_to_another_color_or_normal") return "color";
  if (key === "reduce_opponent_placed_cat_to_one_point") return "shrink";
  if (key === "discard_card_from_any_occupied_cup") return "demolish";
  return null;
}

function canTargetCup(cup) {
  const mode = targetMode();
  if (!mode || !gameState || gameState.game_over) return false;
  if (!isMyTurn() || gameState.phase !== "function" ||
      gameState.pending_action || gameState.your_pending_choice) return false;
  if (mode === "color") return true;
  if (!cup.occupied) return false;
  if (mode === "shrink" && cup.placed_by === gameState.your_player_id) return false;
  return true;
}

function applyFunctionTarget(cup) {
  const card = pendingTargetCard;
  const mode = targetMode();
  if (!card || !mode) return;
  const params = { cup_index: cup.index };
  pendingTargetCard = null;
  sendAction("play_function", { card_instance_id: card.instance_id, params });
  renderGame();
}

function createCupCell(cup, selectedCard) {
  const button = document.createElement("button");
  button.className = "cup-slot";
  button.style.setProperty("--cup-tint", COLOR_TINTS[cup.color] || COLOR_TINTS.normal);
  const canPlace = Boolean(isMyTurn() && gameState.phase === "number" &&
    selectedCard && !cup.occupied && !gameState.pending_action &&
    !gameState.your_pending_choice && !gameState.game_over);
  const canTarget = canTargetCup(cup);
  if (canPlace) button.classList.add("selected-target");
  if (canTarget) button.classList.add("target-option");
  button.disabled = !canPlace && !canTarget;
  const colorLabel = CUP_COLOR_LABELS[cup.color] || cup.color;
  const head = document.createElement("span");
  head.className = "cup-head";
  const dot = document.createElement("span");
  dot.className = "cup-color-dot";
  dot.style.background = COLOR_HEX[cup.color] || "#fff";
  const colorEl = document.createElement("span");
  colorEl.className = "cup-color";
  colorEl.textContent = colorLabel;
  if (COLOR_HEX[cup.color]) colorEl.style.color = COLOR_HEX[cup.color];
  head.append(dot, colorEl);
  button.append(head);

  if (cup.occupied && cup.placed_card) {
    const card = cup.placed_card;
    const placed = document.createElement("strong");
    placed.className = "placed-card";
    placed.textContent = card.kind === "number" ? `${card.value}` : card.name;
    if (card.color && COLOR_HEX[card.color]) placed.style.color = COLOR_HEX[card.color];
    const owner = gameState.players.find(p => p.player_id === cup.placed_by);
    const ownerEl = document.createElement("span");
    ownerEl.className = "cup-owner";
    ownerEl.textContent = owner?.nickname || "玩家";
    const points = document.createElement("span");
    points.className = "cup-points";
    points.textContent = `${cupPoints(cup)} 分`;
    button.append(placed, ownerEl, points);
  } else {
    if (canPlace || canTarget) {
      const action = document.createElement("span");
      action.className = "cup-owner";
      action.textContent = canPlace ? "点击放置" : "点击选择";
      button.append(action);
    }
    if (canPlace && cup.color !== "normal" && cup.color !== "white") {
      const preview = document.createElement("span");
      const isMatchingColor = cup.color === selectedCard.color;
      preview.className = `cup-score-preview ${isMatchingColor ? "doubled" : "zero"}`;
      preview.textContent = isMatchingColor
        ? `${selectedCard.value} × 2 = ${selectedCard.value * 2} 分`
        : "0 分";
      button.append(preview);
    }
  }
  button.addEventListener("click", () => {
    if (canPlace) {
      sendAction("play_number", { card_instance_id: selectedNumberCardId, cup_index: cup.index });
      selectedNumberCardId = null;
      updateHandHint();
      return;
    }
    if (canTarget) applyFunctionTarget(cup);
  });
  return button;
}

function updateHandHint() {
  const hintEl = $("handHint");
  if (!hintEl || !gameState) return;
  const phase = gameState.phase;
  const waitingVeto = gameState.pending_action?.target_id === gameState.your_player_id;
  const myChoice = gameState.your_pending_choice;
  const myTurn = isMyTurn();
  const hand = myHand();
  const canAct = myTurn && !gameState.game_over && !gameState.pending_action && !myChoice;
  let hint;
  if (gameState.game_over) {
    hint = "本局已结束";
  } else if (waitingVeto) {
    hint = "对方正在等待你的否决响应";
  } else if (myChoice) {
    hint = "请完成当前功能牌的选择";
  } else if (!canAct) {
    hint = "等待对手行动";
  } else if (phase === "function") {
    if (pendingTargetCard && targetMode()) {
      hint = `已选「${pendingTargetCard.name}」，点击目标杯位`;
    } else if (hand.some(card => card.kind === "function" && card.effect_key !== "cancel_opponent_function")) {
      hint = "点击功能牌使用，或点「结束功能牌阶段」";
    } else {
      hint = "当前没有可用的功能牌，点「结束功能牌阶段」继续";
    }
  } else if (phase === "number") {
    const selected = hand.find(card => card.instance_id === selectedNumberCardId);
    if (selected) {
      hint = `已选中「${selected.name}」，点击棋盘空格放置`;
    } else if (hand.some(card => card.kind === "number")) {
      hint = "选择数字牌，再点击棋盘空格";
    } else {
      hint = "当前没有可出的数字牌，点「摸一张数字牌并结束回合」";
    }
  } else {
    hint = "等待对手行动";
  }
  hintEl.textContent = hint;
}

function renderHand() {
  const container = $("handCards");
  container.replaceChildren();
  const hand = myHand();
  const myTurn = isMyTurn();
  const newIds = new Set(
    hand.filter(card => !lastHandIds.has(card.instance_id)).map(card => card.instance_id)
  );
  hand.forEach(card => {
    const button = document.createElement("button");
    const isNumber = card.kind === "number";
    button.className = `game-card ${isNumber ? "number-card" : "function-card"}`;
    button.dataset.cardId = card.instance_id;
    if (newIds.has(card.instance_id) && !isNumber) button.classList.add("card-enter");
    if (selectedNumberCardId === card.instance_id) button.classList.add("selected");
    if (pendingTargetCard?.instance_id === card.instance_id) button.classList.add("selected");
    if (isNumber && COLOR_HEX[card.color]) button.style.setProperty("--card-color", COLOR_HEX[card.color]);

    const value = document.createElement("span");
    value.className = "card-value";
    value.textContent = isNumber ? card.value : "🐾";
    if (isNumber && COLOR_HEX[card.color]) value.style.color = COLOR_HEX[card.color];
    const name = document.createElement("span");
    name.className = "card-name";
    name.textContent = card.name;
    const type = document.createElement("span");
    type.className = "card-type";
    type.textContent = isNumber ? `${COLOR_LABELS[card.color] || ""}数字牌` : "功能牌";
    button.append(value, name, type);

    const canUseFunction = myTurn && gameState.phase === "function" &&
      !gameState.pending_action && !gameState.your_pending_choice &&
      card.kind === "function" && card.effect_key !== "cancel_opponent_function" &&
      !gameState.game_over;
    const canSelectNumber = myTurn && gameState.phase === "number" &&
      !gameState.pending_action && !gameState.your_pending_choice &&
      isNumber && !gameState.game_over;
    button.disabled = !(canUseFunction || canSelectNumber);
    button.addEventListener("click", () => {
      if (canUseFunction) playFunctionCard(card);
      else if (canSelectNumber) {
        selectedNumberCardId = selectedNumberCardId === card.instance_id ? null : card.instance_id;
        renderBoard();
        renderHand();
        updateHandHint();
      }
    });
    container.append(button);
  });
  if (!hand.length) {
    const empty = document.createElement("span");
    empty.className = "muted-text";
    empty.textContent = "当前没有手牌";
    container.append(empty);
  }
  animateMyDeals(hand, container, newIds);
}

function animateMyDeals(hand, container, newIds) {
  const isInitial = lastHandIds.size === 0;
  lastHandIds = new Set(hand.map(card => card.instance_id));
  // 数字牌不播放发牌动画，只处理功能牌。
  const functionCards = hand.filter(card => card.kind === "function");
  const newFunctionIds = [...newIds].filter(id =>
    functionCards.some(card => card.instance_id === id)
  );
  if (!newFunctionIds.length || reduceMotion()) return;
  if (isInitial) {
    // 开局发牌：只在本局第 1 回合补间，避免刷新页面时重放整手牌。
    if (initialDealAnimated || (gameState?.turn_number || 1) > 1) return;
    initialDealAnimated = true;
    functionCards.forEach((card, index) => {
      const target = container.querySelector(`[data-card-id="${card.instance_id}"]`);
      window.setTimeout(() => flyDealCard(card.kind, target), 160 + index * 130);
    });
    return;
  }
  newFunctionIds.forEach((id, index) => {
    const target = container.querySelector(`[data-card-id="${id}"]`);
    window.setTimeout(() => flyDealCard("function", target), index * 110);
  });
}

function animateFunctionPlay() {
  const history = gameState?.recent_function_history || [];
  const last = history[history.length - 1];
  const key = last ? `${last.player_id}:${last.card?.instance_id}` : "";
  if (!key) {
    lastFunctionKey = "";
    return;
  }
  if (lastFunctionKey === key) return;
  const firstSeen = lastFunctionKey === null;
  lastFunctionKey = key;
  if (firstSeen || reduceMotion()) return;
  const mine = last.player_id === gameState.your_player_id;
  const origin = mine ? $("handCards") : document.querySelector(".opponent-strip");
  const board = $("cupBoard");
  if (!origin || !board) return;
  showFunctionFocus(
    last.card,
    origin.getBoundingClientRect(),
    board.getBoundingClientRect()
  );
}

function playFunctionCard(card) {
  if (needsGridTarget(card)) {
    if (pendingTargetCard?.instance_id === card.instance_id) {
      cancelTargetSelection();
      return;
    }
    pendingTargetCard = card;
    selectedNumberCardId = null;
    renderGame();
    return;
  }
  sendAction("play_function", { card_instance_id: card.instance_id });
}

function cancelTargetSelection() {
  pendingTargetCard = null;
  renderGame();
}

function renderTargetPanel(panel) {
  const mode = targetMode();
  if (!mode) return;
  const title = document.createElement("div");
  title.className = "pending-title";
  title.textContent = `使用「${pendingTargetCard.name}」`;
  const desc = document.createElement("div");
  desc.className = "pending-desc";
  desc.textContent = mode === "color"
    ? "点击棋盘上要变色的格子，系统会随机选择新颜色。"
    : (mode === "shrink"
      ? "点击对方已经放置喵的格子，把那张喵的分数降为 1 分。"
      : "点击任意已经放置喵的格子，把其中的牌移入弃牌堆。");
  const actions = document.createElement("div");
  actions.className = "pending-actions";
  const cancel = document.createElement("button");
  cancel.textContent = "取消选择";
  cancel.addEventListener("click", cancelTargetSelection);
  actions.append(cancel);
  panel.append(title, desc, actions);
}

function renderPendingPanel() {
  const panel = $("pendingPanel");
  panel.replaceChildren();
  panel.classList.add("hidden");

  if (pendingTargetCard) {
    panel.classList.remove("hidden");
    renderTargetPanel(panel);
    return;
  }

  const pendingAction = gameState.pending_action;
  if (pendingAction && pendingAction.target_id === gameState.your_player_id) {
    panel.classList.remove("hidden");
    const title = document.createElement("div");
    title.className = "pending-title";
    title.textContent = `对方打出了「${pendingAction.card.name}」`;
    const desc = document.createElement("div");
    desc.className = "pending-desc";
    desc.textContent = "你可以使用手中的否决喵取消这张功能牌，也可以放弃响应。";
    const actions = document.createElement("div");
    actions.className = "pending-actions";
    const vetoCards = myHand().filter(c => c.effect_key === "cancel_opponent_function");
    vetoCards.forEach(card => {
      const button = document.createElement("button");
      button.className = "primary";
      button.textContent = `使用否决喵（${card.instance_id.slice(-3)}）`;
      button.addEventListener("click", () => sendAction("veto", { card_instance_id: card.instance_id }));
      actions.append(button);
    });
    const pass = document.createElement("button");
    pass.textContent = "放弃否决";
    pass.addEventListener("click", () => sendAction("pass_reaction"));
    actions.append(pass);
    panel.append(title, desc, actions);
    return;
  }

  const choice = gameState.your_pending_choice;
  if (choice) {
    panel.classList.remove("hidden");
    const title = document.createElement("div");
    title.className = "pending-title";
    title.textContent = choice.choice_type === "discard_own_one"
      ? "贪心喵：选择自己要丢弃的一张手牌"
      : "过河拆喵：选择对方展示的三张手牌之一丢弃";
    const desc = document.createElement("div");
    desc.className = "pending-desc";
    desc.textContent = "点击下方卡牌完成选择。";
    const actions = document.createElement("div");
    actions.className = "pending-actions";
    const sourceCards = choice.revealed_cards || myHand();
    const eligible = new Set(choice.eligible_card_ids || []);
    sourceCards.filter(card => eligible.has(card.instance_id)).forEach(card => {
      const button = document.createElement("button");
      button.textContent = card.name;
      button.addEventListener("click", () => sendAction("choose_discard", { card_instance_id: card.instance_id }));
      actions.append(button);
    });
    panel.append(title, desc, actions);
  }
}

function renderEventLog() {
  const container = $("eventLog");
  container.replaceChildren();
  [...events].reverse().forEach(event => {
    const row = document.createElement("div");
    row.className = "log-entry";
    const time = document.createElement("span");
    time.className = "log-time";
    time.textContent = event.time || "";
    const message = document.createElement("span");
    message.textContent = event.message || "";
    row.append(time, message);
    container.append(row);
  });
}

$("createBtn").addEventListener("click", async () => {
  if (!nickname()) return showMessage("请先输入昵称", true);
  $("createBtn").disabled = true;
  try {
    enterRoom(await api("/api/rooms", { nickname: nickname() }));
    showMessage("");
  } catch (error) {
    showMessage(error.message, true);
  } finally { $("createBtn").disabled = false; }
});

$("joinBtn").addEventListener("click", async () => {
  if (!nickname()) return showMessage("请先输入昵称", true);
  const code = $("roomCode").value.trim();
  if (!/^\d{6}$/.test(code)) return showMessage("请输入 6 位数字邀请码", true);
  $("joinBtn").disabled = true;
  try {
    let playerToken = null;
    const savedRoom = sessionStorage.getItem(`meow-room-${code}`);
    if (savedRoom) {
      try { playerToken = JSON.parse(savedRoom).token || null; }
      catch { sessionStorage.removeItem(`meow-room-${code}`); }
    }
    enterRoom(await api(`/api/rooms/${code}/join`, { nickname: nickname(), player_token: playerToken }));
    showMessage("");
  } catch (error) {
    showMessage(error.message, true);
  } finally { $("joinBtn").disabled = false; }
});

$("copyBtn").addEventListener("click", async () => {
  if (!activeRoom) return;
  try {
    await navigator.clipboard.writeText(activeRoom.code);
    $("copyBtn").textContent = "已复制 ✓";
    setTimeout(() => $("copyBtn").textContent = "复制邀请码", 1500);
  } catch {
    $("copyBtn").textContent = `邀请码：${activeRoom.code}`;
  }
});

$("startGameBtn").addEventListener("click", () => sendAction("start_game"));
$("endFunctionBtn").addEventListener("click", () => sendAction("end_function_phase"));
$("drawBtn").addEventListener("click", () => sendAction("draw_number"));
$("endGameBtn").addEventListener("click", () => {
  sendAction("request_end_game");
});

document.querySelectorAll(".rps-btn").forEach(button => {
  button.addEventListener("click", () => {
    if (button.disabled) return;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      showActionMessage("连接尚未建立，请稍后重试", true);
      return;
    }
    rpsPendingChoice = button.dataset.choice;
    rpsPendingRound = rpsState?.round ?? null;
    renderRps();
    sendAction("rps_choice", { choice: button.dataset.choice });
  });
});

$("chatToggleBtn").addEventListener("click", () => {
  const panel = document.querySelector(".chat-panel");
  if (!panel) return;
  setChatCollapsed(!panel.classList.contains("collapsed"));
});

$("chatForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("chatInput");
  const text = input.value.trim();
  if (!text) return;
  if (!socket || socket.readyState !== WebSocket.OPEN) {
    showActionMessage("连接尚未建立，请稍后重试", true);
    return;
  }
  socket.send(JSON.stringify({ type: "chat_message", text }));
  input.value = "";
  input.focus();
});

$("voiceMicBtn").addEventListener("click", () => {
  if (voiceMicStarting || voiceMicRequested || voiceStream || voiceMicAcknowledged) stopMicrophone(true);
  else void startMicrophone();
});
$("voiceSpeakerBtn").addEventListener("click", () => {
  if (voiceSpeakerRequested || voiceSpeakerAcknowledged || voiceIncoming) stopSpeaker(true);
  else startSpeaker();
});
$("voicePlayBtn").addEventListener("click", () => { void playRemoteVoice(); });

$("playAgainBtn").addEventListener("click", () => {
  selectedNumberCardId = null;
  pendingTargetCard = null;
  showActionMessage("");
  sendAction("restart_game");
});

$("backBtn").addEventListener("click", () => {
  stopVoice(true);
  activeRoom = null;
  gameState = null;
  roomState = null;
  rpsState = null;
  rpsDismissed = false;
  rpsPendingChoice = null;
  selectedNumberCardId = null;
  pendingTargetCard = null;
  chatMessages = [];
  resetAnimationMemory();
  renderChat();
  clearSavedRooms();
  if (reconnectTimer) clearTimeout(reconnectTimer);
  if (socket) socket.close();
  socket = null;
  $("room").classList.add("hidden");
  $("lobby").classList.remove("hidden");
});

$("roomCode").addEventListener("input", event => {
  event.target.value = event.target.value.replace(/\D/g, "").slice(0, 6);
});

window.addEventListener("pagehide", () => stopVoice(true));

function savedRoomKeys() {
  return Object.keys(sessionStorage).filter(key => key.startsWith("meow-room-"));
}

function clearSavedRooms() {
  savedRoomKeys().forEach(key => sessionStorage.removeItem(key));
}

async function restoreSavedRoom() {
  const keys = savedRoomKeys();
  if (!keys.length) return;
  if (keys.length > 1) {
    clearSavedRooms();
    return;
  }
  let saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(keys[0])); } catch { saved = null; }
  if (!saved?.code || !saved?.token || !/^\d{6}$/.test(String(saved.code))) {
    clearSavedRooms();
    return;
  }

  $("createBtn").disabled = true;
  $("joinBtn").disabled = true;
  showMessage("正在恢复上次的房间…");
  try {
    // 邀请码负责找到房间，本地 token 负责找回原座位。
    const data = await api(`/api/rooms/${saved.code}/join`, {
      nickname: saved.nickname || nickname() || "喵星人",
      player_token: saved.token,
    });
    enterRoom(data);
    showMessage("");
  } catch (error) {
    clearSavedRooms();
    showMessage(`上次的房间已失效，请重新创建或输入邀请码（${error.message}）`, true);
  } finally {
    $("createBtn").disabled = false;
    $("joinBtn").disabled = false;
  }
}

restoreSavedRoom();

// ---------- 喵喵助手（本地 RAG 问答） ----------
const AI_CLIENT_KEY = "meow-ai-client-id";
const AI_SESSION_KEY = "meow-ai-session-id";
const AI_INPUT_MAX = 300;
let aiPending = false;
let aiStatusPending = false;

function randomAiId() {
  return crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function aiClientId() {
  let id = localStorage.getItem(AI_CLIENT_KEY);
  if (!id) {
    id = randomAiId();
    localStorage.setItem(AI_CLIENT_KEY, id);
  }
  return id;
}

function aiSessionId() {
  let id = sessionStorage.getItem(AI_SESSION_KEY);
  if (!id) {
    id = randomAiId();
    sessionStorage.setItem(AI_SESSION_KEY, id);
  }
  return id;
}

function setAiHint(text, isError = false) {
  const hint = $("aiHint");
  hint.textContent = text;
  hint.classList.toggle("error", isError);
}

function setAiBusy(busy) {
  $("aiSendBtn").disabled = busy;
  $("aiInput").disabled = busy;
}

function scrollAiToBottom() {
  const box = $("aiMessages");
  box.scrollTop = box.scrollHeight;
}

function appendAiMessage(role, text) {
  const container = $("aiMessages");
  container.querySelector(".ai-empty")?.remove();
  const row = document.createElement("div");
  row.className = `ai-msg ${role}`;
  const bubble = document.createElement("div");
  bubble.className = "ai-bubble";
  bubble.textContent = text;
  row.append(bubble);
  container.append(row);
  scrollAiToBottom();
  return bubble;
}

async function refreshAiStatus() {
  if (aiStatusPending) return;
  aiStatusPending = true;
  try {
    const response = await fetch("/api/ai/status");
    const data = await response.json().catch(() => ({}));
    if (aiPending) return;
    const available = response.ok && data.available && Number(data.document_count) > 0;
    setAiHint(available ? "" : "喵喵助手暂时无法回答，请稍后再试。", !available);
  } catch {
    if (!aiPending) setAiHint("喵喵助手暂时无法回答，请稍后再试。", true);
  } finally {
    aiStatusPending = false;
  }
}

function setAiPanelOpen(open) {
  $("aiPanel").classList.toggle("hidden", !open);
  $("aiToggleBtn").classList.toggle("active", open);
  $("aiToggleBtn").setAttribute("aria-expanded", String(open));
  if (!open) return;
  void refreshAiStatus();
  $("aiInput").focus();
}

async function sendAiQuestion(raw) {
  if (aiPending) return;
  const text = (raw || "").trim();
  if (!text) return;
  if (text.length > AI_INPUT_MAX) {
    setAiHint(`问题过长，最多 ${AI_INPUT_MAX} 个字符`, true);
    return;
  }

  aiPending = true;
  setAiBusy(true);
  setAiHint("");
  appendAiMessage("user", text);
  $("aiInput").value = "";
  const bubble = appendAiMessage("assistant", "正在思考…");
  bubble.classList.add("thinking");

  let answer = "";
  try {
    const response = await fetch("/api/ai/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        client_id: aiClientId(),
        session_id: aiSessionId(),
      }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || `请求失败（${response.status}）`);
    }
    if (!response.body) throw new Error("当前浏览器不支持流式回答");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const eventText = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");

        for (const line of eventText.split("\n")) {
          if (!line.startsWith("data:")) continue;
          const data = line.slice(5).trim();
          if (!data || data === "[DONE]") continue;
          let payload = null;
          try { payload = JSON.parse(data); } catch { continue; }

          if (payload.type === "content") {
            bubble.classList.remove("thinking");
            answer += payload.content || "";
            bubble.textContent = answer;
            scrollAiToBottom();
          } else if (payload.type === "error") {
            bubble.classList.remove("thinking");
            answer += `${answer ? "\n" : ""}暂时无法继续回答，请稍后再试。`;
            bubble.textContent = answer;
          }
        }
      }
    }

    if (!answer) {
      bubble.classList.remove("thinking");
      bubble.textContent = "没有收到回答，请稍后再试。";
    }
  } catch {
    bubble.classList.remove("thinking");
    bubble.textContent = answer
      ? `${answer}\n回答中断，请稍后再试。`
      : "喵喵助手暂时无法回答，请稍后再试。";
  } finally {
    aiPending = false;
    setAiBusy(false);
    $("aiInput").focus();
  }
}

$("aiToggleBtn").addEventListener("click", () => {
  setAiPanelOpen($("aiPanel").classList.contains("hidden"));
});
$("aiCloseBtn").addEventListener("click", () => setAiPanelOpen(false));
$("aiForm").addEventListener("submit", (event) => {
  event.preventDefault();
  void sendAiQuestion($("aiInput").value);
});
$("aiInput").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    void sendAiQuestion($("aiInput").value);
  }
});
document.querySelectorAll(".ai-suggestion").forEach(button => {
  button.addEventListener("click", () => {
    setAiPanelOpen(true);
    void sendAiQuestion(button.dataset.question || button.textContent);
  });
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("aiPanel").classList.contains("hidden")) {
    setAiPanelOpen(false);
  }
});
