# -*- coding: utf-8 -*-
"""课程备份 JSON 的基础结构验证。"""


def validate_restore_records(data):
    """
    验证备份根节点及 records 字段。

    返回 records 列表。
    不修改数据库，也不执行任何文件操作。
    """

    if not isinstance(data, dict):
        raise ValueError(
            "备份文件格式错误：根节点必须是对象。"
        )

    if "records" not in data:
        raise ValueError(
            "备份文件缺少 records 字段，不能执行恢复。"
        )

    records = data["records"]

    if not isinstance(records, list):
        raise ValueError(
            "备份中的 records 必须是列表。"
        )

    return records


def validate_backup(data):
    """缺少日程的旧版与明确给出空列表的新版必须区分。"""
    from calendar_events import validate_calendar
    from datetime import date

    rows = validate_restore_records(data)
    version = data.get("backup_version", 1)
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError("不支持的备份版本")
    if any(not isinstance(r, dict) for r in rows):
        raise ValueError("课程记录内容无效")
    templates = data.get("templates", {})
    if not (isinstance(templates, dict) and isinstance(templates.get("weekly_templates", []), list)
            and isinstance(templates.get("teachers", {}), dict)
            and all(isinstance(t, dict) for t in templates.get("weekly_templates", []))):
        raise ValueError("课程模板或教师配置无效")
    if not isinstance(data.get("holidays", []), list):
        raise ValueError("节假日必须是日期列表")
    for item in data.get("holidays", []):
        date.fromisoformat(item)
    if version < 3:
        if "calendar_events" in data or "calendar_event_exceptions" in data:
            raise ValueError("日程字段与备份版本不一致")
        return None
    if "templates" not in data or "holidays" not in data:
        raise ValueError("新版备份配置不完整")
    return validate_calendar(data.get("calendar_events"), data.get("calendar_event_exceptions"))


def validate_restore(data):
    from calculations import calculate_one_record, parse_time

    calendar = validate_backup(data)
    for row in data["records"]:
        calculate_one_record(row)
    for template in data.get("templates", {}).get("weekly_templates", []):
        for field in ("id", "student", "grade", "weekday", "start", "end", "subject"):
            if not isinstance(template.get(field), str):
                raise ValueError(f"课程模板缺少有效的 {field}")
        parse_time(template["start"])
        parse_time(template["end"])
        teachers = template.get("teachers", [])
        if not isinstance(teachers, (str, list)) or any(not isinstance(t, str) for t in teachers):
            raise ValueError("模板教师格式无效")
    return calendar


def restore_preview(db, data):
    calendar = validate_restore(data)
    current = db.backup_tables()

    def change(name, rows):
        before = current[name]
        active = lambda items: sum(r.get("deleted_at") is None for r in items)
        return f"{active(before)} → {active(rows)}（含已删除 {len(before)} → {len(rows)}）"

    lines = ["课程 " + change("records", data["records"])]
    if calendar is None:
        lines.append("旧版备份，将保留现有个人日程和例外。")
    else:
        events, exceptions = calendar
        lines.append("个人日程 " + change("calendar_events", events))
        lines.append(f"例外 {len(current['calendar_event_exceptions'])} → {len(exceptions)}")
        if not events and current["calendar_events"]:
            lines.append("注意：此备份将清空全部个人日程！")
    lines.append("恢复将覆盖课程和备份包含的配置。恢复前会创建数据库快照。")
    return "\n".join(lines)


def restore_backup(db, data, templates_path, holidays_path):
    """配置在数据库提交前原子替换，写入或提交异常时按原始字节还原。"""
    import json
    import os
    import tempfile
    from pathlib import Path
    calendar = validate_restore(data)
    payloads = {}
    if "templates" in data:
        payloads[Path(templates_path)] = data["templates"]
    if "holidays" in data:
        payloads[Path(holidays_path)] = {"holidays": data["holidays"]}
    snapshot = db.create_backup()
    with tempfile.TemporaryDirectory(dir=db.path.parent) as folder:
        staged = []
        applied = []
        for i, (path, payload) in enumerate(payloads.items()):
            new = Path(folder) / f"{i}.new"
            old = Path(folder) / f"{i}.old"
            if path.exists():
                old.write_bytes(path.read_bytes())
            new.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            staged.append((path, new, old))

        def apply():
            for path, new, old in staged:
                os.replace(new, path)
                applied.append((path, old))

        try:
            db.replace_records(data["records"], backup=False, calendar=calendar, apply_config=apply)
        except Exception:
            for path, old in reversed(applied):
                if old.exists():
                    os.replace(old, path)
                else:
                    path.unlink(missing_ok=True)
            raise
    return snapshot
