# -*- coding: utf-8 -*-
"""
学生统计工具。

1. 查询指定学生的月度课程情况。
2. 按学生统计课程数量。
3. 按学生分摊课时费并进行收入排名。

多人课程按参与学生人数平均分摊课时工资。
学生信息费不纳入学生个人课时费统计。
"""

from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from .data import CourseDatabase
from .data import get_month_income


def _split_student_names(value):
    """拆分课程记录中的学生姓名。"""

    if not value:
        return []

    text = str(value)

    # 兼容原 App 可能使用的多种分隔符
    for separator in ("、", "，", ",", ";", "；", "/"):
        text = text.replace(separator, "|")

    names = [
        name.strip()
        for name in text.split("|")
        if name.strip()
    ]

    # 去重，保留原始顺序
    return list(dict.fromkeys(names))


def _get_student_names(row):
    """获取一条课程记录中的学生名单。"""

    names = _split_student_names(
        row.get("学生姓名")
    )

    if names:
        return names

    # 一对一记录的姓名字段为空时，不虚构学生
    return []


def _get_month_student_data(year, month, database=None):
    """构建指定月份的学生统计数据。"""

    year = int(year)
    month = int(month)

    if not 1 <= month <= 12:
        raise ValueError("月份必须在 1 到 12 之间。")

    db = database or CourseDatabase()

    result = get_month_income(
        year,
        month,
        database=db
    )

    students = defaultdict(lambda: {
        "课程数量": 0,
        "总课时": 0.0,
        "课时工资": 0.0,
        "课程明细": [],
        "年级": set(),
        "学科": set(),
        "地点": set(),
    })

    for row in result["rows"]:

        names = _get_student_names(row)

        if not names:
            continue

        # 以真实姓名数量为准，避免学生人数与姓名数量不一致
        student_count = len(names)

        course_hours = float(
            row.get("总课时") or 0
        )

        course_salary = float(
            row.get("课时工资") or 0
        )

        # 多人课程平均分摊
        salary_per_student = (
            course_salary / student_count
        )

        for name in names:

            item = students[name]

            item["课程数量"] += 1
            item["总课时"] += course_hours
            item["课时工资"] += salary_per_student

            grade = row.get("年级")
            subject = row.get("学科")
            location = row.get("地点")

            if grade:
                item["年级"].add(str(grade))

            if subject:
                item["学科"].add(str(subject))

            if location:
                item["地点"].add(str(location))

            item["课程明细"].append({
                "日期": row.get("日期"),
                "开始时间": row.get("开始时间"),
                "结束时间": row.get("结束时间"),
                "年级": grade,
                "学科": subject,
                "地点": location,
                "课程类型": row.get("课程类型"),
                "总课时": course_hours,
                "分摊课时费": round(
                    salary_per_student, 2
                ),
            })

    # 整理最终数据，暂时保留未舍入的学生课时工资
    final_students = {}

    for name, item in students.items():

        final_students[name] = {
            "学生姓名": name,
            "课程数量": item["课程数量"],
            "总课时": round(item["总课时"], 2),
            "_原始课时工资": Decimal(str(item["课时工资"])),
            "年级": sorted(item["年级"]),
            "学科": sorted(item["学科"]),
            "地点": sorted(item["地点"]),
            "课程明细": item["课程明细"],
        }

    # 使用最大余数法分配到分，确保学生收入合计等于原 App 课时费
    target_cents = int(
        (
            Decimal(str(result["summary"]["课时费"])) * 100
        ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )

    raw_cents = {
        name: item["_原始课时工资"] * 100
        for name, item in final_students.items()
    }

    allocated_cents = {
        name: int(value.to_integral_value(rounding=ROUND_FLOOR))
        for name, value in raw_cents.items()
    }

    remaining_cents = target_cents - sum(
        allocated_cents.values()
    )

    # 小数余数较大的学生优先获得剩余分币
    remainder_order = sorted(
        raw_cents,
        key=lambda name: (
            -(raw_cents[name] - allocated_cents[name]),
            name
        )
    )

    if remaining_cents < 0 or remaining_cents > len(remainder_order):
        raise ArithmeticError("学生课时费分币分配异常，请检查工资数据。")

    for name in remainder_order[:remaining_cents]:
        allocated_cents[name] += 1

    for name, item in final_students.items():
        item["课时工资"] = allocated_cents[name] / 100
        del item["_原始课时工资"]

    # 学生分摊收入合计与原 App 课时费核对
    distributed_total = round(
        sum(
            item["课时工资"]
            for item in final_students.values()
        ),
        2
    )

    original_total = round(
        float(result["summary"]["课时费"]),
        2
    )

    return {
        "年份": year,
        "月份": month,
        "学生数量": len(final_students),
        "学生数据": final_students,
        "学生课时费合计": distributed_total,
        "原 App 课时费": original_total,
        "课时费核对差额": round(
            distributed_total - original_total,
            2
        ),
        "学生信息费": float(
            result["summary"].get("学生信息费", 0)
        ),
        "月工资合计": float(result["total_salary"]),
    }


def get_student_stats(
    student_name,
    year,
    month,
    database=None
):
    """查询指定学生的月度统计。"""

    if not student_name or not str(student_name).strip():
        raise ValueError("学生姓名不能为空。")

    data = _get_month_student_data(
        year,
        month,
        database
    )

    name = str(student_name).strip()

    student = data["学生数据"].get(name)

    if student is None:
        return {
            "年份": data["年份"],
            "月份": data["月份"],
            "学生姓名": name,
            "找到学生": False,
            "提示": "该月份没有找到该学生的课程记录。",
        }

    return {
        "年份": data["年份"],
        "月份": data["月份"],
        "找到学生": True,
        **student,
    }


def get_month_student_ranking(
    year,
    month,
    limit=20,
    database=None
):
    """按课程数量统计学生排名。"""

    limit = int(limit)

    if not 1 <= limit <= 100:
        raise ValueError("limit 必须在 1 到 100 之间。")

    data = _get_month_student_data(
        year,
        month,
        database
    )

    ranking = sorted(
        data["学生数据"].values(),
        key=lambda x: (
            -x["课程数量"],
            -x["总课时"],
            x["学生姓名"]
        )
    )

    return {
        "年份": data["年份"],
        "月份": data["月份"],
        "学生数量": data["学生数量"],
        "排名依据": "课程数量",
        "排名": ranking[:limit],
    }


def get_month_student_income_ranking(
    year,
    month,
    limit=20,
    database=None
):
    """按学生分摊课时费统计收入排名。"""

    limit = int(limit)

    if not 1 <= limit <= 100:
        raise ValueError("limit 必须在 1 到 100 之间。")

    data = _get_month_student_data(
        year,
        month,
        database
    )

    ranking = sorted(
        data["学生数据"].values(),
        key=lambda x: (
            -x["课时工资"],
            x["学生姓名"]
        )
    )

    return {
        "年份": data["年份"],
        "月份": data["月份"],
        "学生数量": data["学生数量"],
        "排名依据": "分摊课时费",
        "排名": ranking[:limit],
        "学生课时费合计": data["学生课时费合计"],
        "原 App 课时费": data["原 App 课时费"],
        "课时费核对差额": data["课时费核对差额"],
    }
