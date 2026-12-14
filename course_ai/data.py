
# -*- coding: utf-8 -*-

import sqlite3

from contextlib import closing
from pathlib import Path

import calculations

from database import COLUMNS


class NoCoursesError(Exception):
    """指定月份没有有效课程。"""


class CourseDatabase:
    """
    AI 专用只读数据库。

    每次提问或本机查询创建一次课程快照。
    数据库连接在读取完成后立即关闭。
    """

    def __init__(self, db_path):

        path = Path(db_path).resolve()

        if not path.is_file():
            raise FileNotFoundError("没有找到课程数据库。")

        uri = path.as_uri() + "?mode=ro"

        columns = ", ".join(
            f'"{column}"'
            for column in COLUMNS
        )

        with closing(
            sqlite3.connect(
                uri,
                uri=True,
                timeout=15
            )
        ) as conn:

            conn.row_factory = sqlite3.Row

            conn.execute("PRAGMA query_only = ON")

            rows = conn.execute(
                f"""
                SELECT {columns}
                FROM records
                WHERE deleted_at IS NULL
                ORDER BY 日期 DESC, 开始时间 DESC
                """
            ).fetchall()

        self._rows = [dict(row) for row in rows]

        # 仅在当前查询期间复用工资计算结果
        self.month_cache = {}

    def get_all_records(self):

        return list(self._rows)

    def get_month_records(self, year, month):

        year = int(year)
        month = int(month)

        if not 1 <= year <= 9999:
            raise ValueError("年份不合法。")

        if not 1 <= month <= 12:
            raise ValueError("月份不合法。")

        prefix = f"{year:04d}-{month:02d}-"

        return [
            row for row in self._rows
            if str(row.get("日期") or "").startswith(prefix)
        ]

    def get_day_records(self, day):

        rows = [
            row for row in self._rows
            if row.get("日期") == str(day)
        ]

        return sorted(
            rows,
            key=lambda row: row.get("开始时间") or ""
        )

    def get_overtime_records(self, year, month):

        return [
            row
            for row in self.get_month_records(year, month)
            if float(row.get("三倍课时") or 0) > 0
        ]

    def get_database_stats(self):

        return {
            "课程总数": len(self._rows),
            "加班课程数": sum(
                float(row.get("三倍课时") or 0) > 0
                for row in self._rows
            ),
            "数据库模式": "只读",
        }


def get_month_income(year, month, database=None):
    """
    复用原 App 工资计算模块。

    传入完整有效历史记录，
    保留跨月自然周信息费的计算规则。
    """

    if database is None:
        raise ValueError("尚未连接课程数据库。")

    year = int(year)
    month = int(month)

    key = (year, month)

    if key in database.month_cache:
        return database.month_cache[key]

    result = calculations.salary_for_month(
        database.get_all_records(),
        year,
        month
    )

    if not result["rows"]:
        raise NoCoursesError(
            f"{year}年{month}月没有有效课程记录。"
        )

    # 直接复用原 App 已经计算好的加班工资
    overtime_rows = []

    for row in result["overtime_rows"]:

        overtime_rows.append({
            "日期": row["日期"],
            "开始时间": row["开始时间"],
            "结束时间": row["结束时间"],
            "学生姓名": row["学生姓名"],
            "年级": row["匹配年级"],
            "学生人数": row["匹配学生人数"],
            "三倍课时": row["实际加班课时"],
            "额外折算课时": row["额外增加课时"],
            "额外加班收入": row["加班增加工资"],
        })

    result["overtime"] = {
        "加班课程数量": len(overtime_rows),
        "加班额外折算课时": round(
            sum(
                row["额外折算课时"]
                for row in overtime_rows
            ),
            2
        ),
        "加班额外收入": result["overtime_salary"],
        "加班明细": overtime_rows,
    }

    result["holiday_count"] = len(
        calculations.HOLIDAYS
    )

    database.month_cache[key] = result

    return result
