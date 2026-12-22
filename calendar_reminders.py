"""本地日程提醒。Android 原生队列在启动、变更、恢复和每日刷新。"""
from datetime import datetime, timedelta
import json

from calendar_events import occurrences


def upcoming(db, now, horizon=60):
    results = []
    for event, exceptions in db.calendar_sources(reminders=True):
        offsets = {event["reminder_minutes"]}
        for ex in exceptions:
            if ex["action"] == "override":
                offsets.add(json.loads(ex["override_data"]).get("reminder_minutes"))
        for offset in offsets - {None}:
            advance = timedelta(minutes=offset)
            first = (now + advance - timedelta(hours=1)).date()
            last = (now + advance + timedelta(days=horizon)).date()
            for item in occurrences(event, exceptions, first, last):
                if item["reminder_minutes"] != offset:
                    continue
                due = datetime.fromisoformat(item["start_at"]) - advance
                if now - timedelta(hours=1) <= due <= now + timedelta(days=horizon):
                    original = item.get("_original", item["start_at"])
                    results.append(dict(key=f"{item['id']}/{original}/{item['start_at']}/{offset}",
                                        title=item["title"], start=item["start_at"],
                                        due=due.isoformat(timespec="minutes")))
    return sorted(results, key=lambda x: x["due"])


class Reminders:
    def __init__(self, app):
        self.app = app
        self.native = None
        self.sent = set()
        self.queue = []
        self.day = None
        self.status = "应用运行期间提醒"
        from kivy.utils import platform
        if platform == "android":
            try:
                from jnius import autoclass
                self.activity = autoclass("org.kivy.android.PythonActivity").mActivity
                self.native = autoclass("org.localcourse.calendar.ReminderReceiver")
            except Exception:
                self.status = "未加载后台服务，仅应用内提醒"

    def request(self):
        if self.native:
            from jnius import autoclass
            if autoclass("android.os.Build$VERSION").SDK_INT >= 33:
                from android.permissions import request_permissions
                from kivy.clock import Clock
                request_permissions(["android.permission.POST_NOTIFICATIONS"],
                                    lambda *_: Clock.schedule_once(lambda dt: self.refresh()))

    def refresh(self, *_, ask=False):
        try:
            if ask:
                self.request()
        except Exception:
            self.status = "通知授权失败，仅应用内提醒"
        try:
            self._refresh()
        except Exception:
            self.queue = []
            self.day = None
            self.status = "提醒更新失败，稍后重试"

    def _refresh(self):
        now = datetime.now()
        self.queue = upcoming(self.app.db, now)
        self.day = now.date()
        self.background = False
        if self.native:
            try:
                self.background = self.native.enabled(self.activity)
                self.native.update(self.activity, json.dumps(self.queue, ensure_ascii=False)
                                   if self.background else "[]")
                self.status = ("系统提醒已启用，省电策略可能延迟" if self.background
                               else "通知权限或渠道关闭，仅应用内提醒")
            except Exception:
                self.background = False
                self.status = "系统调度失败，仅应用内提醒"
        self.tick()

    def tick(self, *_):
        now = datetime.now()
        if self.day != now.date():
            return self.refresh()
        if self.background:
            return
        due = []
        while self.queue and datetime.fromisoformat(self.queue[0]["due"]) <= now:
            item = self.queue.pop(0)
            if item["key"] not in self.sent:
                self.sent.add(item["key"])
                due.append(item["start"].replace("T", " ") + "  " + item["title"])
        if due:
            self.app.notice("日程提醒", "\n".join(due))
