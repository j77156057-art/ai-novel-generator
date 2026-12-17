"""在当前写作渠道并行执行小批量独立请求，按提交顺序返回。"""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import logging

log = logging.getLogger(__name__)


def run_batch(chat, provider, jobs):
    """线程只接收模型与纯数据，不接触写作会话的数据库对象。"""
    def call(system, data):
        try:
            reply = chat(provider, system, data)
            return reply.strip() if isinstance(reply, str) else ""
        except Exception:
            log.warning("写作批次中的一个模型请求未完成")
            return None

    if len(jobs) <= 1:
        return [call(*job) for job in jobs]
    with ThreadPoolExecutor(max_workers=min(len(jobs), 4), thread_name_prefix="writing") as pool:
        requests = [pool.submit(copy_context().run, call, *job) for job in jobs]
        return [request.result() for request in requests]
