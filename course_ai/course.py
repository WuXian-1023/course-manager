# -*- coding: utf-8 -*-
"""
CourseManagerAgent 课程查询工具。

功能：
1. 查询指定日期的课程
2. 查询指定月份的课程
3. 查询全部课程
4. 查询数据库统计信息

注意：
只读取原 App 数据库，不修改任何课程记录。
"""

from datetime import date

from .data import CourseDatabase


def _format_course(row):
    """整理课程记录，返回适合 Agent 使用的字典。"""

    return {
        "日期": row.get("日期"),
        "开始时间": row.get("开始时间"),
        "结束时间": row.get("结束时间"),
        "学生姓名": row.get("学生姓名"),
        "年级": row.get("年级"),
        "学科": row.get("学科"),
        "学生人数": row.get("学生人数"),
        "地点": row.get("地点"),
        "课程类型": row.get("课程类型"),
        "正常课时": row.get("正常课时"),
        "三倍课时": row.get("三倍课时"),
        "总课时": row.get("总课时"),
        "任课老师": row.get("任课老师"),
    }


def get_day_courses(day, database=None):
    """
    查询指定日期的课程。

    day 格式：YYYY-MM-DD
    """

    try:
        day = date.fromisoformat(str(day)).isoformat()
    except ValueError as exc:
        raise ValueError(
            "日期格式错误，请使用 YYYY-MM-DD。"
        ) from exc

    db = database or CourseDatabase()

    records = db.get_day_records(day)

    return {
        "查询日期": day,
        "课程数量": len(records),
        "课程列表": [
            _format_course(row)
            for row in records
        ],
    }


def get_month_courses(year, month, database=None):
    """查询指定月份的全部课程。"""

    year = int(year)
    month = int(month)

    if not 1 <= year <= 9999:
        raise ValueError("年份不合法。")

    if not 1 <= month <= 12:
        raise ValueError("月份必须在 1 到 12 之间。")

    db = database or CourseDatabase()

    records = db.get_month_records(year, month)

    return {
        "查询月份": f"{year:04d}-{month:02d}",
        "课程数量": len(records),
        "课程列表": [
            _format_course(row)
            for row in records
        ],
    }


def get_all_courses(limit=100, database=None):
    """
    查询全部课程。

    limit：最多返回多少条，默认100条。
    """

    limit = int(limit)

    if not 1 <= limit <= 1000:
        raise ValueError("查询数量必须在 1 到 1000 之间。")

    db = database or CourseDatabase()

    records = db.get_all_records()

    return {
        "课程总数": len(records),
        "本次返回数量": min(len(records), limit),
        "是否还有更多": len(records) > limit,
        "课程列表": [
            _format_course(row)
            for row in records[:limit]
        ],
    }


def get_course_database_stats(database=None):
    """查询课程数据库统计信息。"""

    db = database or CourseDatabase()

    return db.get_database_stats()
