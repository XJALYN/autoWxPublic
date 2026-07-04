import logging
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from backend.database import add_log, get_config, set_config
from backend.services.workflow import WorkflowEngine

logger = logging.getLogger(__name__)


class SchedulerService:
    _instance: Optional["SchedulerService"] = None

    def __init__(self) -> None:
        self.scheduler = BackgroundScheduler()
        self._job_id = "autowechat_cron"
        self._profile_job_prefix = "profile_cron_"

    @classmethod
    def get(cls) -> "SchedulerService":
        if cls._instance is None:
            cls._instance = SchedulerService()
        return cls._instance

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
            add_log("info", "scheduler", "APScheduler 已启动")
        self.reload_schedule()

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def _remove_profile_jobs(self) -> None:
        for job in list(self.scheduler.get_jobs()):
            if job.id.startswith(self._profile_job_prefix):
                self.scheduler.remove_job(job.id)

    def _register_cron_job(self, job_id: str, cron: str, callback, label: str) -> None:
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)
        if not cron or cron == "—":
            return
        try:
            parts = cron.split()
            if len(parts) != 5:
                add_log("warn", "scheduler", f"Cron 格式无效 ({label}): {cron}")
                return
            trigger = CronTrigger(
                minute=parts[0],
                hour=parts[1],
                day=parts[2],
                month=parts[3],
                day_of_week=parts[4],
            )
            self.scheduler.add_job(
                callback,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
            )
            add_log("info", "scheduler", f"定时任务已注册 ({label}): {cron}")
        except Exception as exc:
            add_log("error", "scheduler", f"Cron 解析失败 ({label}): {exc}")
            logger.exception("Cron parse error")

    def reload_schedule(self) -> None:
        from backend.api.repository import get_enabled_profiles_with_schedule

        enabled = get_config("schedule.enabled", False)
        cron = get_config("schedule.cron", "0 8,12 * * *")

        if self.scheduler.get_job(self._job_id):
            self.scheduler.remove_job(self._job_id)

        if enabled and cron and cron != "—":
            self._register_cron_job(self._job_id, cron, self._run_scheduled_global, "全局")

        self._remove_profile_jobs()
        for profile in get_enabled_profiles_with_schedule():
            pid = profile["id"]
            pcron = profile.get("schedule_cron")
            if not pcron or pcron == "—":
                continue
            self._register_cron_job(
                f"{self._profile_job_prefix}{pid}",
                pcron,
                lambda p=profile: self._run_scheduled_profile(p),
                profile.get("name") or f"profile #{pid}",
            )

    def _run_scheduled_global(self) -> None:
        from backend.api.repository import get_default_publish_context

        account_id, profile_id = get_default_publish_context()
        if not account_id:
            add_log("warn", "scheduler", "全局定时触发跳过：无已启用的流水线/公众号")
            return
        add_log("info", "scheduler", "全局定时触发工作流")
        WorkflowEngine.get().start_task("cron", account_id, profile_id)

    def _run_scheduled_profile(self, profile: dict) -> None:
        name = profile.get("name") or f"#{profile['id']}"
        add_log("info", "scheduler", f"流水线定时触发: {name}")
        WorkflowEngine.get().start_task(
            trigger_type="cron",
            account_id=profile["account_id"],
            profile_id=profile["id"],
        )

    def build_cron_from_settings(self, times: list[str], weekdays: list[int]) -> str:
        if not times:
            return "—"
        hours = ",".join(str(int(t.split(":")[0])) for t in sorted(times))
        day_part = "*" if len(weekdays) == 7 else ",".join(str(d) for d in sorted(weekdays))
        return f"0 {hours} * * {day_part}"

    def update_schedule_settings(self, enabled: bool, times: list[str], weekdays: list[int]) -> dict:
        cron = self.build_cron_from_settings(times, weekdays) if enabled else "—"
        set_config("schedule.enabled", enabled)
        set_config("schedule.times", times)
        set_config("schedule.weekdays", weekdays)
        set_config("schedule.cron", cron)
        self.reload_schedule()
        return {"enabled": enabled, "times": times, "weekdays": weekdays, "cron": cron}
