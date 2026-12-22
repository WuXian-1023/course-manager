"""日历日期、计划匹配与布局。仅生成展示数据，不写入课程。"""
from collections import defaultdict
from datetime import timedelta
from heapq import heappop, heappush
import re

from calculations import parse_date, parse_time


def visible_dates(day, weekly=False):
    first = day if weekly else day.replace(day=1)
    monday = first - timedelta(days=first.weekday())
    return [monday + timedelta(days=i) for i in range(7 if weekly else 42)]


def minutes(value):
    if value == "24:00":
        return 1440
    t = parse_time(value)
    return t.hour * 60 + t.minute


def slot_at(fraction):
    """从时间轴顶部开始的相对位置，向下对齐半小时。"""
    return max(0, min(47, int(fraction * 48))) * 30


def key(row):
    students = sorted(s.strip() for s in re.split(r"[、，,;；\n]", row["学生姓名"]) if s.strip())
    return (tuple(students), row["学科"].strip(), minutes(row["开始时间"]), minutes(row["结束时间"]))


def agenda(dates, rows, templates=(), teacher=""):
    days = {day: [] for day in dates}
    matched = defaultdict(set)
    for row in rows:
        if row.get("deleted_at") is not None:
            continue
        day = parse_date(row["日期"])
        if day not in days:
            continue
        matched[day].add(key(row))
        if teacher in (row.get("任课老师") or ""):
            days[day].append(row)

    for day, items in days.items():
        for t in templates:
            if t.get("weekday") != "周" + "一二三四五六日"[day.weekday()]:
                continue
            teachers = t.get("teachers") or []
            plan = {"日期": day.isoformat(), "开始时间": t["start"], "结束时间": t["end"],
                    "学生姓名": t["student"], "学科": t["subject"], "地点": t.get("location", ""),
                    "任课老师": "、".join(teachers) if isinstance(teachers, list) else teachers,
                    "_plan": t}
            if key(plan) not in matched[day] and teacher in plan["任课老师"]:
                items.append(plan)
        items.sort(key=lambda r: minutes(r["开始时间"]))
    return days


def lanes(rows):
    """按连通重叠组分列。返回课程、开始分钟、结束分钟、列号、组宽。"""
    spans = [(minutes(r["开始时间"]), minutes(r["结束时间"]), r) for r in rows]
    group, busy, free = [], [], []
    width = 0
    for start, end, row in sorted(spans, key=lambda s: (s[0], -s[1])):
        while busy and busy[0][0] <= start:
            heappush(free, heappop(busy)[1])
        if not busy:
            for item in group:
                yield (*item, width)
            group, free, width = [], [], 0
        if end <= start:
            continue
        index = heappop(free) if free else width
        width = max(width, index + 1)
        heappush(busy, (end, index))
        group.append((row, start, end, index))
    for item in group:
        yield (*item, width)


class Gesture:
    """输入 dp 位移，首次确认方向后锁定，防止滚动末尾误触。"""
    axis = None

    def move(self, dx, dy):
        if not self.axis and max(abs(dx), abs(dy)) >= 10:
            self.axis = "x" if abs(dx) > 1.4 * abs(dy) else "y"
        return self.axis

    def release(self, dx, dy):
        if not self.move(dx, dy):
            return "tap"
        if self.axis == "x" and abs(dx) >= 48:
            return "next" if dx < 0 else "previous"
        return "cancel"
