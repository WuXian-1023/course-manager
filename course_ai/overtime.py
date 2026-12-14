# -*- coding: utf-8 -*-
"""
CourseManagerAgent 加班分析工具。

功能：
1. 查询指定月份加班统计
2. 查询指定日期加班明细
3. 查询指定月份全部加班明细

计算原则：
直接复用 tools.income.py 的加班分析结果，
不重复计算工资，也不重复增加月工资。
"""

from .data import get_month_income


def get_month_overtime(year, month, database=None):
    """
    查询指定月份的加班统计和加班明细。
    """

    year = int(year)
    month = int(month)

    if not 1 <= year <= 9999:
        raise ValueError("年份不合法。")

    if not 1 <= month <= 12:
        raise ValueError("月份必须在 1 到 12 之间。")

    result = get_month_income(year, month, database=database)

    overtime = result["overtime"]

    return {
        "查询月份": f"{year:04d}-{month:02d}",
        "加班课程数量": overtime["加班课程数量"],
        "额外折算课时": overtime["加班额外折算课时"],
        "加班额外收入": overtime["加班额外收入"],
        "加班明细": overtime["加班明细"],
        "月工资合计": result["total_salary"],
        "说明": "加班额外收入已包含在月工资中，仅作工资构成分析，不重复计入。",
    }


def get_day_overtime(day, database=None):
    """
    查询指定日期的加班课程。

    day 格式：YYYY-MM-DD
    """

    day = str(day)

    if len(day) != 10:
        raise ValueError("日期格式必须为 YYYY-MM-DD。")

    try:
        year, month, _ = map(int, day.split("-"))
    except ValueError as exc:
        raise ValueError("日期格式必须为 YYYY-MM-DD。") from exc

    if not 1 <= month <= 12:
        raise ValueError("月份必须在 1 到 12 之间。")

    result = get_month_overtime(year, month, database=database)

    records = [
        row
        for row in result["加班明细"]
        if row.get("日期") == day
    ]

    return {
        "查询日期": day,
        "加班课程数量": len(records),
        "加班额外折算课时": round(
            sum(row["额外折算课时"] for row in records), 2
        ),
        "加班额外收入": round(
            sum(row["额外加班收入"] for row in records), 2
        ),
        "加班明细": records,
    }


def format_overtime_report(result):
    """格式化加班统计报告。"""

    lines = [
        f"========== {result['查询月份']} 加班统计 ==========",
        "",
        f"加班课程数量：{result['加班课程数量']} 节",
        f"额外折算课时：{result['额外折算课时']:.2f} 课时",
        f"加班额外收入：{result['加班额外收入']:.2f} 元",
        f"月工资合计：{result['月工资合计']:.2f} 元",
        "",
        "【加班课程明细】",
    ]

    for row in result["加班明细"]:
        lines.append(
            f"{row['日期']} "
            f"{row['开始时间']}-{row['结束时间']} "
            f"{row['学生姓名']} "
            f"额外收入：{row['额外加班收入']:.2f} 元"
        )

    lines.extend([
        "",
        result["说明"],
    ])

    return "\n".join(lines)
