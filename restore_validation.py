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
