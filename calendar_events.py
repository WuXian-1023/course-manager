"""个人日程采用本地墙钟时间，区间左闭右开，全天截止日为次日零点。"""
from datetime import date, datetime, timedelta
import json
import re
import uuid

CATEGORIES = dict(course="学习", work="工作", life="生活", important="重要",
                  personal="个人", other="其他")
FIELDS = ("id", "title", "description", "start_at", "end_at", "all_day", "category",
          "color", "timezone", "reminder_minutes", "recurrence_rule", "recurrence_until",
          "created_at", "updated_at", "deleted_at")
EX_FIELDS = ("event_id", "occurrence_start", "action", "override_data", "updated_at")


def validate_event(event):
    if not isinstance(event, dict) or set(event) != set(FIELDS):
        raise ValueError("日程字段缺失或不受支持")
    uuid.UUID(str(event["id"]))
    for key in ("title", "description", "timezone", "id"):
        if not isinstance(event[key], str):
            raise ValueError("日程文本格式错误")
    if not event["title"].strip() or event["category"] not in CATEGORIES:
        raise ValueError("请填写日程标题和有效分类")
    color = event["color"]
    if color is not None and not re.fullmatch("#[0-9a-fA-F]{6}", str(color)):
        raise ValueError("颜色格式应为 #RRGGBB")
    start, end = (datetime.fromisoformat(event[k]) for k in ("start_at", "end_at"))
    if (start >= end or start.tzinfo or end.tzinfo or
            any(t.second or t.microsecond for t in (start, end))):
        raise ValueError("请使用本地时间，结束时间必须晚于开始时间")
    if event["all_day"] not in (0, 1) or (event["all_day"] and
            any(t.hour or t.minute for t in (start, end))):
        raise ValueError("全天事件必须以零点为边界")
    for key in ("created_at", "updated_at", "deleted_at"):
        if key != "deleted_at" or event[key] is not None:
            datetime.fromisoformat(event[key])
    reminder = event["reminder_minutes"]
    if reminder is not None and (type(reminder) is not int or not 0 <= reminder <= 525600):
        raise ValueError("提醒分钟数无效")
    rule = event["recurrence_rule"]
    parse_rule(rule)
    until = event["recurrence_until"]
    if until is not None and (not rule or date.fromisoformat(until) < start.date()):
        raise ValueError("重复截止日期无效")
    return dict(event, start_at=start.isoformat(timespec="minutes"),
                end_at=end.isoformat(timespec="minutes"))


def validate_calendar(events, exceptions):
    if not isinstance(events, list) or not isinstance(exceptions, list):
        raise ValueError("日程与例外必须是列表")
    events = [validate_event(e) for e in events]
    ids = {e["id"]: e for e in events}
    if len(ids) != len(events):
        raise ValueError("日程 ID 重复")
    seen = set()
    for ex in exceptions:
        if not isinstance(ex, dict) or set(ex) != set(EX_FIELDS):
            raise ValueError("例外字段错误")
        key = ex["event_id"], ex["occurrence_start"]
        if key in seen or key[0] not in ids or ex["action"] not in ("skip", "override"):
            raise ValueError("日程例外重复或无效")
        seen.add(key)
        datetime.fromisoformat(key[1])
        datetime.fromisoformat(ex["updated_at"])
        if ex["action"] == "override":
            patch = json.loads(ex["override_data"])
            if not isinstance(patch, dict) or set(patch) - set(FIELDS[1:10]):
                raise ValueError("例外数据错误")
            validate_event(dict(ids[key[0]], recurrence_until=None, **patch))
    return events, exceptions


def segments(event, first, last):
    """只展开可见日期，片段引用同一原始日程。"""
    if event["deleted_at"] is not None:
        return
    start, end = (datetime.fromisoformat(event[k]) for k in ("start_at", "end_at"))
    day = max(first, start.date())
    while day <= last and day <= end.date():
        left = start.strftime("%H:%M") if day == start.date() else "00:00"
        right = end.strftime("%H:%M") if day == end.date() else "24:00"
        if left < right:
            yield {"_event": event, "日期": day.isoformat(), "开始时间": left, "结束时间": right,
                   "学科": event["title"], "学生姓名": CATEGORIES[event["category"]]}
        if day == last:
            break
        day += timedelta(days=1)


FREQUENCIES = {"daily": "每天", "weekly": "每周", "monthly": "每月", "yearly": "每年"}


def parse_rule(raw):
    if raw is None:
        return {}
    rule = json.loads(raw)
    if not isinstance(rule, dict) or rule.get("freq") not in FREQUENCIES:
        raise ValueError("重复频率无效")
    interval = rule.get("interval", 1)
    days = rule.get("days", [])
    if type(interval) is not int or not 1 <= interval <= 999:
        raise ValueError("重复间隔应为 1 到 999")
    if (not isinstance(days, list) or any(type(d) is not int or not 0 <= d <= 6 for d in days)
            or (days and rule["freq"] != "weekly")):
        raise ValueError("重复星期无效")
    return dict(freq=rule["freq"], interval=interval, days=sorted(set(days)))


def matches(anchor, day, rule):
    if day < anchor:
        return False
    interval = rule.get("interval", 1)
    diff = (day - anchor).days
    if rule["freq"] == "daily":
        return diff % interval == 0
    if rule["freq"] == "weekly":
        week = (diff + anchor.weekday()) // 7
        return week % interval == 0 and day.weekday() in (rule.get("days") or [anchor.weekday()])
    if rule["freq"] == "monthly":
        months = (day.year-anchor.year)*12 + day.month-anchor.month
        return day.day == anchor.day and months % interval == 0
    return (day.month, day.day) == (anchor.month, anchor.day) and (day.year-anchor.year) % interval == 0


def occurrences(event, exceptions, first, last):
    """按原实例时间处理例外，改期后的实例可落在其他月份。"""
    if event["deleted_at"] is not None:
        return
    start = datetime.fromisoformat(event["start_at"])
    end = datetime.fromisoformat(event["end_at"])
    lower = datetime.combine(first, datetime.min.time())
    upper = datetime.combine(last, datetime.max.time())
    rule = parse_rule(event["recurrence_rule"])
    if not rule:
        if start <= upper and end > lower:
            yield event
        return
    until = date.fromisoformat(event["recurrence_until"]) if event["recurrence_until"] else date.max
    excluded = set()
    for ex in exceptions:
        old = datetime.fromisoformat(ex["occurrence_start"])
        excluded.add(old)
        if ex["action"] == "override" and old.date() <= until:
            changed = validate_event(dict(event, recurrence_until=None, **json.loads(ex["override_data"])))
            changed["recurrence_until"] = event["recurrence_until"]
            if datetime.fromisoformat(changed["start_at"]) <= upper and datetime.fromisoformat(changed["end_at"]) > lower:
                yield dict(changed, _original=ex["occurrence_start"])
    duration = end - start
    begin = max(start.toordinal(), first.toordinal() - duration.days - 1)
    for ordinal in range(begin, min(last, until).toordinal()+1):
        day = date.fromordinal(ordinal)
        if not matches(start.date(), day, rule):
            continue
        instance = datetime.combine(day, start.time())
        if instance in excluded or datetime.max - instance < duration or instance + duration <= lower:
            continue
        stamp = instance.isoformat(timespec="minutes")
        yield dict(event, start_at=stamp, end_at=(instance+duration).isoformat(timespec="minutes"),
                   _original=stamp)
