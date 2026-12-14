# -*- coding: utf-8 -*-
"""
课程分类统计工具。

支持：
1. 按年级统计
2. 按学科统计
3. 按地点统计
4. 按任课老师统计

统计数据直接使用原 App 的工资计算结果：
- 课程数量：按课程记录数量统计
- 总课时：使用原 App 的总课时字段
- 课时费：使用原 App 计算后的课时工资

不修改数据库，不重新计算工资。
"""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from .data import get_month_income


# 支持的统计维度
DIMENSIONS = {
    "年级": "年级",
    "学科": "学科",
    "地点": "地点",
    "任课老师": "任课老师",
}


def _to_decimal(value):
    """安全转换为 Decimal。"""

    return Decimal(str(value or 0))


def _round_money(value):
    """金额保留两位小数。"""

    return float(
        value.quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP
        )
    )


def get_month_course_analytics(
    year,
    month,
    dimension,
    database=None
):
    """
    获取指定月份的课程分类统计。

    参数：
        year：年份
        month：月份
        dimension：统计维度
                   年级、学科、地点、任课老师
        database：可选数据库实例

    返回：
        分类统计结果。
    """

    year = int(year)
    month = int(month)
    dimension = str(dimension).strip()

    if not 1 <= year <= 9999:
        raise ValueError("年份不合法。")

    if not 1 <= month <= 12:
        raise ValueError("月份必须在 1 到 12 之间。")

    if dimension not in DIMENSIONS:
        raise ValueError(
            "统计维度必须是：年级、学科、地点、任课老师。"
        )

    field = DIMENSIONS[dimension]

    # 直接复用原 App 工资计算结果
    result = get_month_income(
        year,
        month,
        database=database
    )

    rows = result["rows"]

    groups = defaultdict(lambda: {
        "课程数量": 0,
        "总课时": Decimal("0"),
        "课时费": Decimal("0"),
    })

    for row in rows:

        category = row.get(field)

        if category is None or not str(category).strip():
            category = "未填写"
        else:
            category = str(category).strip()

        item = groups[category]

        item["课程数量"] += 1

        item["总课时"] += _to_decimal(
            row.get("总课时")
        )

        item["课时费"] += _to_decimal(
            row.get("课时工资")
        )

    # 原 App 的课时费总额，作为核对基准
    original_salary = _to_decimal(
        result["summary"]["课时费"]
    )

    total_hours = sum(
        (
            _to_decimal(row.get("总课时"))
            for row in rows
        ),
        Decimal("0")
    )

    total_salary = sum(
        (
            _to_decimal(row.get("课时工资"))
            for row in rows
        ),
        Decimal("0")
    )

    # 按课时费从高到低排序
    ranking = sorted(
        groups.items(),
        key=lambda item: (
            -item[1]["课时费"],
            -item[1]["总课时"],
            item[0]
        )
    )

    statistics = []

    for category, item in ranking:

        salary = item["课时费"]

        percentage = (
            salary / original_salary * 100
            if original_salary > 0
            else Decimal("0")
        )

        statistics.append({
            "分类": category,
            "课程数量": item["课程数量"],
            "总课时": round(float(item["总课时"]), 2),
            "课时费": _round_money(salary),
            "课时费占比": round(float(percentage), 2),
        })

    return {
        "年份": year,
        "月份": month,
        "统计维度": dimension,
        "课程总数": len(rows),
        "总课时": round(float(total_hours), 2),
        "课时费合计": _round_money(total_salary),
        "原 App 课时费": _round_money(original_salary),
        "课时费核对差额": _round_money(
            total_salary - original_salary
        ),
        "分类数量": len(statistics),
        "分类统计": statistics,
    }
