"""后台任务执行：Web 触发的流水线任务在线程池中运行，状态可轮询。

设计：
- 同一任务类型不允许并发重入（避免重复烧 LLM 额度）
- 任务输出捕获到内存环形缓冲，供 Web 界面查看日志
- 任务执行复用 CLI 的 cmd_* 逻辑（SimpleNamespace 模拟 argparse 参数）
"""
from __future__ import annotations

import io
import logging
import threading
import time
import traceback
from types import SimpleNamespace

log = logging.getLogger("goi.web.tasks")

TASKS = {
    "collect": "采集全部启用来源",
    "analyze": "需求信号识别与痛点提取",
    "cluster": "相似需求聚类",
    "evaluate": "机会评分",
    "analyze-competitors": "竞品分析（需 LLM）",
    "report": "生成周报",
    "run": "全流程（collect→analyze→cluster→evaluate→report）",
    "radar-collect": "GitHub 雷达：采集高增长项目快照（每周）",
    "radar-analyze": "GitHub 雷达：副业启发分析",
    "sitegen": "生成公开静态站（不含推送）",
}

_DEFAULT_ARGS = {
    "collect": dict(source=None),
    "analyze": dict(limit=100),
    "cluster": dict(),
    "evaluate": dict(),
    "analyze-competitors": dict(),
    "report": dict(days=7),
    "run": dict(source=None, limit=100, days=7),
    "radar-collect": dict(),
    "radar-analyze": dict(top_n=None),
    "sitegen": dict(output=None, push=False),
}


class TaskRegistry:
    def __init__(self):
        self._lock = threading.Lock()
        self._running: dict[str, dict] = {}
        self._history: list[dict] = []

    def start(self, name: str, main_module) -> tuple[bool, str]:
        with self._lock:
            if name in self._running:
                return False, f"任务 {name} 正在运行中"
            if name not in TASKS:
                return False, f"未知任务 {name}"
            record = {
                "name": name,
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "status": "running",
                "log": "",
            }
            self._running[name] = record

        thread = threading.Thread(
            target=self._execute, args=(name, main_module, record), daemon=True
        )
        thread.start()
        return True, f"任务 {name} 已启动"

    def _execute(self, name: str, main_module, record: dict):
        buffer = io.StringIO()
        handler = logging.StreamHandler(buffer)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            func = getattr(main_module, f"cmd_{name.replace('-', '_')}")
            func(SimpleNamespace(**_DEFAULT_ARGS[name]))
            record["status"] = "success"
        except Exception:
            record["status"] = "failed"
            record["log"] += "\n" + traceback.format_exc()
        finally:
            root.removeHandler(handler)
            record["log"] = (buffer.getvalue() + record["log"])[-20000:]
            record["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            with self._lock:
                self._running.pop(name, None)
                self._history.insert(0, record)
                self._history = self._history[:50]

    def status(self) -> dict:
        with self._lock:
            return {
                "running": dict(self._running),
                "history": list(self._history),
            }


registry = TaskRegistry()
