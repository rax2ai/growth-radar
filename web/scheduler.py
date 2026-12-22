"""APScheduler 集成：定时任务的 Web 可配置管理。

- 调度配置存 SQLite settings 表（键 scheduler_jobs，JSON），重启后自动恢复
- 每个任务可设：禁用 / 每 N 小时 / 每天定时 / 每周某日定时
- 频率建议见方案 §10.2 与使用惯例：采集每天、分析聚类评分报告每周
"""
from __future__ import annotations

import json
import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

log = logging.getLogger("goi.web.scheduler")

SCHEDULABLE = {
    "collect": "采集（每天建议）",
    "analyze": "需求分析（每周建议）",
    "cluster": "需求聚类（每周建议）",
    "evaluate": "机会评分（每周建议）",
    "report": "生成周报（每周建议）",
    "run": "全流程",
    "radar-collect": "GitHub 雷达采集（每周建议，先于 radar-analyze）",
    "radar-analyze": "GitHub 雷达分析（每周建议）",
    "sitegen": "生成公开静态站（每周，分析之后）",
}

DEFAULTS = {
    "collect": {"enabled": True, "mode": "daily", "hour": 7, "minute": 0},
    "report": {"enabled": True, "mode": "weekly", "day_of_week": 5, "hour": 8, "minute": 0},
}


class SchedulerManager:
    def __init__(self, repo, main_module):
        self.repo = repo
        self.main = main_module
        self.scheduler = BackgroundScheduler(timezone="Asia/Shanghai")

    # ---------- 配置读写 ----------

    def load_configs(self) -> dict:
        raw = self.repo.get_setting("scheduler_jobs")
        configs = json.loads(raw) if raw else {}
        for name in SCHEDULABLE:
            configs.setdefault(name, {"enabled": False, "mode": "daily", "hour": 7, "minute": 0})
            if name in DEFAULTS and "scheduler_jobs" not in (raw or ""):
                configs[name] = {**configs[name], **DEFAULTS[name]}
        return configs

    def save_config(self, name: str, cfg: dict):
        configs = self.load_configs()
        configs[name] = cfg
        self.repo.set_setting("scheduler_jobs", json.dumps(configs, ensure_ascii=False))
        self._apply(name, cfg)

    # ---------- 调度执行 ----------

    def _run_job(self, name: str):
        from .tasks import registry

        ok, msg = registry.start(name, self.main)
        log.info("定时任务触发 %s：%s", name, msg)

    @staticmethod
    def _trigger(cfg: dict):
        mode = cfg.get("mode", "daily")
        hour = int(cfg.get("hour", 7))
        minute = int(cfg.get("minute", 0))
        if mode == "interval":
            return IntervalTrigger(hours=max(int(cfg.get("every_hours", 24)), 1))
        if mode == "weekly":
            return CronTrigger(day_of_week=int(cfg.get("day_of_week", 5)),
                               hour=hour, minute=minute)
        return CronTrigger(hour=hour, minute=minute)

    def _apply(self, name: str, cfg: dict):
        job_id = f"goi_{name}"
        self.scheduler.remove_job(job_id) if self.scheduler.get_job(job_id) else None
        if cfg.get("enabled"):
            self.scheduler.add_job(
                self._run_job, trigger=self._trigger(cfg), args=[name],
                id=job_id, name=f"GOI {name}", replace_existing=True,
            )
            log.info("定时任务已注册：%s -> %s", name, cfg)

    def start(self):
        if not self.scheduler.running:
            self.scheduler.start()
        for name, cfg in self.load_configs().items():
            self._apply(name, cfg)

    def next_runs(self) -> dict:
        result = {}
        for name in SCHEDULABLE:
            job = self.scheduler.get_job(f"goi_{name}")
            result[name] = job.next_run_time.strftime("%Y-%m-%d %H:%M") if job and job.next_run_time else None
        return result

    def shutdown(self):
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
