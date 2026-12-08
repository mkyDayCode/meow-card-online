"""RAG 检索步骤推送：把检索过程中的阶段性信息实时送到 SSE 队列。"""
import asyncio

_RAG_STEP_QUEUE = None  # asyncio.Queue，由问答入口在流式回答前设置
_RAG_STEP_LOOP = None   # 事件循环，用于跨线程安全调度


def set_rag_step_queue(queue):
    """设置步骤队列，并捕获当前事件循环以便从工作线程调度。"""
    global _RAG_STEP_QUEUE, _RAG_STEP_LOOP
    _RAG_STEP_QUEUE = queue
    if queue:
        try:
            _RAG_STEP_LOOP = asyncio.get_running_loop()
        except RuntimeError:
            _RAG_STEP_LOOP = asyncio.get_event_loop()
    else:
        _RAG_STEP_LOOP = None


def emit_rag_step(icon: str, label: str, detail: str = ""):
    """向队列发送一个检索步骤；支持从检索线程安全调用。"""
    global _RAG_STEP_QUEUE, _RAG_STEP_LOOP
    if _RAG_STEP_QUEUE is None or _RAG_STEP_LOOP is None:
        return
    step = {"icon": icon, "label": label, "detail": detail}
    try:
        if not _RAG_STEP_LOOP.is_closed():
            _RAG_STEP_LOOP.call_soon_threadsafe(_RAG_STEP_QUEUE.put_nowait, step)
    except Exception:
        pass
