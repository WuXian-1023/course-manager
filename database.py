
# -*- coding: utf-8 -*-
"""
课程管理软件数据库模块

改进内容：
1. SQLite 事务保护
2. 自动数据库快照备份
3. 最多保留最近 20 份备份
4. 安全恢复课程记录
5. 数据库完整性检查
6. 数据库结构版本管理
7. 批量复制课程时使用事务
"""

import sqlite3
import json
from calendar_events import occurrences, parse_rule, matches
from calendar_events import FIELDS, EX_FIELDS, validate_event, validate_calendar
import uuid

from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from contextlib import contextmanager


COLUMNS = [
    "日期",
    "开始时间",
    "结束时间",
    "正常课时",
    "三倍课时",
    "总课时",
    "地点",
    "学生人数",
    "课程类型",
    "学生姓名",
    "学科",
    "年级",
    "任课老师",
]

DB_VERSION = 3
DEFAULT_BACKUP_COUNT = 20


def _val(value):
    return "" if value is None else str(value)


class Database:

    def __init__(self, path):
        self.path = Path(path)

        # 创建数据库所在目录
        self.path.parent.mkdir(parents=True, exist_ok=True)

        self._initialize()

    # -------------------------------------------------
    # 数据库连接
    # -------------------------------------------------

    @contextmanager
    def connect(self):
        """
        自动管理数据库连接：
        正常结束时提交，异常时回滚，最后关闭连接。
        """

        conn = sqlite3.connect(
            str(self.path),
            timeout=30
        )

        conn.row_factory = sqlite3.Row

        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 30000")

            yield conn

            conn.commit()

        except Exception:
            conn.rollback()
            raise

        finally:
            conn.close()

    # -------------------------------------------------
    # 初始化数据库
    # -------------------------------------------------

    @staticmethod
    def _utc_now():
        """返回统一的 UTC 时间，便于多设备同步。"""
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _backup_connection(self, conn):
        """
        使用 SQLite 原生 backup API 创建迁移前快照。
        不直接复制数据库文件，兼容 WAL 模式。
        """
        backup_dir = self.path.parent / "backups" / "migrations"
        backup_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = backup_dir / f"course_manager_pre_v3_{timestamp}_{uuid.uuid4().hex}.db"

        destination = None

        try:
            destination = sqlite3.connect(str(backup_path))
            conn.backup(destination)
            destination.commit()
            if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("迁移快照完整性检查失败")
        except Exception:
            if backup_path.exists():
                backup_path.unlink()
            raise
        finally:
            if destination is not None:
                destination.close()

        return str(backup_path)

    def _initialize(self):

        with self.connect() as conn:

            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")

            current_version = conn.execute(
                "PRAGMA user_version"
            ).fetchone()[0]

            if current_version > DB_VERSION:
                raise RuntimeError(
                    "数据库版本高于当前软件版本，"
                    "请使用较新版本的软件打开。"
                )

            if current_version == DB_VERSION:
                return
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                # 写锁阻止其他写入；独立读连接执行 backup，避免写事务自锁。
                with self.connect() as source:
                    self._backup_connection(source)

            # 判断是否已经存在旧数据库
            table_exists = conn.execute("""
                SELECT 1
                FROM sqlite_master
                WHERE type = 'table' AND name = 'records'
            """).fetchone() is not None

            old_record_count = 0

            if table_exists:
                old_record_count = conn.execute(
                    "SELECT COUNT(*) FROM records"
                ).fetchone()[0]

            if current_version == 2 and table_exists:
                conn.execute("CREATE TEMP TABLE original AS SELECT * FROM records")

            # 创建课程表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    日期 TEXT,
                    开始时间 TEXT,
                    结束时间 TEXT,
                    正常课时 REAL,
                    三倍课时 REAL,
                    总课时 REAL,
                    地点 TEXT,
                    学生人数 INTEGER,
                    课程类型 TEXT,
                    学生姓名 TEXT,
                    学科 TEXT,
                    年级 TEXT,
                    任课老师 TEXT,
                    cloud_id TEXT,
                    updated_at TEXT,
                    deleted_at TEXT,
                    sync_status TEXT NOT NULL DEFAULT 'pending',
                    device_id TEXT
                )
            """)

            # 检查现有字段，兼容旧版本数据库
            existing = {
                row["name"]
                for row in conn.execute(
                    "PRAGMA table_info(records)"
                ).fetchall()
            }

            column_types = {
                "日期": "TEXT",
                "开始时间": "TEXT",
                "结束时间": "TEXT",
                "正常课时": "REAL",
                "三倍课时": "REAL",
                "总课时": "REAL",
                "地点": "TEXT",
                "学生人数": "INTEGER",
                "课程类型": "TEXT",
                "学生姓名": "TEXT",
                "学科": "TEXT",
                "年级": "TEXT",
                "任课老师": "TEXT",

                # 云同步字段
                "cloud_id": "TEXT",
                "updated_at": "TEXT",
                "deleted_at": "TEXT",
                "sync_status": "TEXT NOT NULL DEFAULT 'pending'",
                "device_id": "TEXT",
            }

            for name, data_type in column_types.items():

                if name not in existing:
                    conn.execute(
                        f'ALTER TABLE records ADD COLUMN "{name}" {data_type}'
                    )

            if current_version < 2:
                # 为旧记录补充同步信息
                now = self._utc_now()

                rows = conn.execute("""
                    SELECT id, cloud_id, updated_at, sync_status
                    FROM records
                    ORDER BY id
                """).fetchall()

                used_cloud_ids = set()

                for row in rows:

                    cloud_id = row["cloud_id"]

                    # UUID 不存在或重复时重新生成
                    if not cloud_id or cloud_id in used_cloud_ids:
                        cloud_id = str(uuid.uuid4())

                        conn.execute("""
                            UPDATE records
                            SET cloud_id = ?
                            WHERE id = ?
                        """, (cloud_id, row["id"]))

                    used_cloud_ids.add(cloud_id)

                    # 补充更新时间
                    if not row["updated_at"]:
                        conn.execute("""
                            UPDATE records
                            SET updated_at = ?
                            WHERE id = ?
                        """, (now, row["id"]))

                    # 旧记录首次迁移时全部进入待同步状态
                    if not row["sync_status"]:
                        conn.execute("""
                            UPDATE records
                            SET sync_status = 'pending'
                            WHERE id = ?
                        """, (row["id"],))

            # 创建同步状态表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sync_state (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT
                )
            """)

            # 原有查询索引
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_records_date
                ON records (日期)
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_records_date_start
                ON records (日期, 开始时间)
            """)

            # 云同步索引
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_records_cloud_id
                ON records (cloud_id)
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_records_sync_status
                ON records (sync_status)
            """)

            # 确认迁移没有丢失记录
            new_record_count = conn.execute(
                "SELECT COUNT(*) FROM records"
            ).fetchone()[0]

            if new_record_count != old_record_count:
                raise RuntimeError(
                    "数据库迁移失败："
                    f"迁移前 {old_record_count} 条，"
                    f"迁移后 {new_record_count} 条。"
                )

            # 确认 UUID 完整且唯一
            uuid_result = conn.execute("""
                SELECT
                    COUNT(*) AS total,
                    COUNT(cloud_id) AS uuid_count,
                    COUNT(DISTINCT cloud_id) AS unique_count
                FROM records
            """).fetchone()

            if (
                uuid_result["total"] != uuid_result["uuid_count"]
                or uuid_result["total"] != uuid_result["unique_count"]
            ):
                raise RuntimeError(
                    "数据库迁移失败：课程 UUID 存在缺失或重复。"
                )

            self._install_calendar(conn)
            if current_version == 2 and table_exists:
                if conn.execute("SELECT * FROM original EXCEPT SELECT * FROM records LIMIT 1").fetchone():
                    raise RuntimeError("迁移改变了课程数据")
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("迁移后完整性检查失败")
            # 所有步骤成功后才更新数据库版本
            conn.execute(
                f"PRAGMA user_version = {DB_VERSION}"
            )

    # -------------------------------------------------
    # 数据库完整性检查
    # -------------------------------------------------


    def integrity_check(self):
        """检查 SQLite 数据库完整性。"""

        with self.connect() as conn:

            result = conn.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

        return result

    def add_records_bulk(self, rows):
        """批量导入课程，保留原有去重逻辑并生成云同步信息。"""

        if not rows:
            return 0, 0

        numeric_columns = {
            "正常课时", "三倍课时", "总课时", "学生人数"
        }

        def value_key(value, column):
            if value is None or value == "":
                return ""

            if column in numeric_columns:
                try:
                    number = float(value)
                    return (
                        str(int(number))
                        if number.is_integer()
                        else f"{number:.6f}".rstrip("0").rstrip(".")
                    )
                except (TypeError, ValueError):
                    pass

            return str(value).strip()

        columns_sql = ",".join(
            f'"{name}"' for name in COLUMNS
        )

        all_columns = COLUMNS + [
            "cloud_id",
            "updated_at",
            "deleted_at",
            "sync_status",
            "device_id",
        ]

        insert_columns = ",".join(
            f'"{name}"' for name in all_columns
        )

        placeholders = ",".join("?" for _ in all_columns)

        inserted = 0
        skipped = 0

        with self.connect() as connection:

            # 仅使用未删除课程进行去重。
            # 已软删除的课程允许重新导入。
            existing_rows = connection.execute(
                f"""
                SELECT {columns_sql}
                FROM records
                WHERE deleted_at IS NULL
                """
            ).fetchall()

            existing = {
                tuple(
                    value_key(row[index], column)
                    for index, column in enumerate(COLUMNS)
                )
                for row in existing_rows
            }

            batch = []

            for row in rows:

                values = [
                    row.get(column, "")
                    for column in COLUMNS
                ]

                key = tuple(
                    value_key(value, column)
                    for value, column in zip(values, COLUMNS)
                )

                if key in existing:
                    skipped += 1
                    continue

                existing.add(key)

                batch.append(
                    values + [
                        str(uuid.uuid4()),
                        self._utc_now(),
                        None,
                        "pending",
                        row.get("device_id"),
                    ]
                )

            if batch:
                connection.executemany(
                    f"""
                    INSERT INTO records ({insert_columns})
                    VALUES ({placeholders})
                    """,
                    batch
                )

                inserted = len(batch)

        return inserted, skipped

    # -------------------------------------------------
    # 数据库备份
    # -------------------------------------------------

    def create_backup(self, keep=DEFAULT_BACKUP_COUNT):
        """
        使用 SQLite 原生 backup API 备份。

        不直接复制正在使用的数据库文件，
        避免 WAL 模式下备份不完整。
        """

        backup_dir = self.path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime(
            "%Y%m%d_%H%M%S_%f"
        )

        backup_path = (
            backup_dir /
            f"course_manager_{timestamp}.db"
        )

        destination = None

        try:

            with self.connect() as source:

                destination = sqlite3.connect(
                    str(backup_path)
                )

                source.backup(destination)

                destination.commit()

        except Exception:

            if backup_path.exists():
                backup_path.unlink()

            raise

        finally:

            if destination is not None:
                destination.close()

        # 保留最近 keep 份备份
        backups = sorted(
            (p for p in backup_dir.glob("course_manager_*.db") if not p.name.startswith("course_manager_pre_")),
            key=lambda p: p.stat().st_mtime,
            reverse=True
        )

        for old_backup in backups[max(1, keep):]:

            try:
                old_backup.unlink()
            except OSError:
                pass

        return str(backup_path)

    def list_backups(self):

        backup_dir = self.path.parent / "backups"

        if not backup_dir.exists():
            return []

        backups = sorted(
            backup_dir.glob("course_manager_*.db"),
            key=lambda p: p.stat().st_mtime,
            reverse=True
        )

        return [str(p) for p in backups]

    # -------------------------------------------------
    # 新增课程
    # -------------------------------------------------

    def add_record(self, row):
        """新增课程，并自动生成云同步信息。"""

        values = [
            row.get(key, "")
            for key in COLUMNS
        ]

        cloud_values = [
            str(uuid.uuid4()),
            self._utc_now(),
            None,
            "pending",
            row.get("device_id"),
        ]

        all_columns = COLUMNS + [
            "cloud_id",
            "updated_at",
            "deleted_at",
            "sync_status",
            "device_id",
        ]

        fields = ",".join(
            f'"{key}"' for key in all_columns
        )

        placeholders = ",".join(
            "?" for _ in all_columns
        )

        with self.connect() as conn:
            conn.execute(
                f"""
                INSERT INTO records ({fields})
                VALUES ({placeholders})
                """,
                values + cloud_values
            )
    # -------------------------------------------------
    # 查询课程
    # -------------------------------------------------

    def get_records(self, keyword="", include_deleted=False):
        """
        查询课程记录。

        默认排除软删除记录。
        include_deleted=True 时返回全部记录，供完整备份和云同步使用。
        """

        conditions = []
        params = []

        if not include_deleted:
            conditions.append("deleted_at IS NULL")

        if keyword:
            like = f"%{keyword}%"

            search_columns = [
                "学生姓名",
                "学科",
                "地点",
                "年级",
                "任课老师",
            ]

            search_condition = " OR ".join(
                f'"{column}" LIKE ?'
                for column in search_columns
            )

            conditions.append(f"({search_condition})")
            params.extend([like] * len(search_columns))

        where_sql = (
            "WHERE " + " AND ".join(conditions)
            if conditions
            else ""
        )

        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM records
                {where_sql}
                ORDER BY 日期 DESC, 开始时间 DESC
                """,
                params
            ).fetchall()

        return [dict(row) for row in rows]

    def get_records_by_date(self, d, include_deleted=False):
        """按日期查询课程，默认排除软删除记录。"""

        conditions = ["日期 = ?"]
        params = [d]

        if not include_deleted:
            conditions.append("deleted_at IS NULL")

        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM records
                WHERE {" AND ".join(conditions)}
                ORDER BY 开始时间
                """,
                params
            ).fetchall()

        return [dict(row) for row in rows]

    def get_month_records(self, year, month, include_deleted=False):
        """按月份查询课程，默认排除软删除记录。"""

        prefix = f"{year:04d}-{month:02d}"

        conditions = ["日期 LIKE ?"]
        params = [prefix + "%"]

        if not include_deleted:
            conditions.append("deleted_at IS NULL")

        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM records
                WHERE {" AND ".join(conditions)}
                ORDER BY 日期 DESC, 开始时间 DESC
                """,
                params
            ).fetchall()

        return [dict(row) for row in rows]

    # -------------------------------------------------
    # 修改课程
    # -------------------------------------------------

    def update_record(self, rid, row):
        """修改课程，保留原 cloud_id 并标记为待同步。"""

        values = [
            row.get(key, "")
            for key in COLUMNS
        ]

        assignments = ", ".join(
            f'"{column}" = ?'
            for column in COLUMNS
        )

        with self.connect() as conn:

            cursor = conn.execute(
                f"""
                UPDATE records
                SET
                    {assignments},
                    cloud_id = CASE
                        WHEN cloud_id IS NULL OR cloud_id = ''
                        THEN ?
                        ELSE cloud_id
                    END,
                    updated_at = ?,
                    sync_status = 'pending'
                WHERE id = ?
                """,
                values + [
                    str(uuid.uuid4()),
                    self._utc_now(),
                    rid,
                ]
            )

            return cursor.rowcount > 0

    # -------------------------------------------------
    # 删除课程
    # -------------------------------------------------

    # -------------------------------------------------
    # 删除课程
    # -------------------------------------------------

    def soft_delete_record(self, rid):
        """
        软删除课程。

        不真正删除数据库记录，而是设置 deleted_at，
        让云端同步时能够识别这条记录已经被删除。
        """

        now = self._utc_now()

        with self.connect() as conn:

            cursor = conn.execute("""
                UPDATE records
                SET
                    deleted_at = ?,
                    updated_at = ?,
                    sync_status = 'pending'
                WHERE id = ?
                  AND deleted_at IS NULL
            """, (now, now, rid))

            return cursor.rowcount > 0

    def delete_record(self, rid):
        """
        物理删除课程。

        暂时保留旧接口，避免影响现有代码。
        云同步正式接入后，正常删除应改用 soft_delete_record。
        """

        with self.connect() as conn:

            cursor = conn.execute(
                "DELETE FROM records WHERE id = ?",
                (rid,)
            )

            return cursor.rowcount > 0

    # -------------------------------------------------
    # 复制上一周课程
    # -------------------------------------------------

    def copy_week(self, target_monday):
        """复制上一周课程，每条新课程生成独立的云同步 ID。"""

        if isinstance(target_monday, datetime):
            target_monday = target_monday.date()

        if not isinstance(target_monday, date):
            target_monday = date.fromisoformat(
                str(target_monday)[:10]
            )

        source_monday = target_monday - timedelta(days=7)
        source_sunday = source_monday + timedelta(days=6)

        start = source_monday.isoformat()
        end = source_sunday.isoformat()

        with self.connect() as conn:

            rows = conn.execute("""
                SELECT * FROM records
                WHERE 日期 >= ? AND 日期 <= ?
                  AND deleted_at IS NULL
                ORDER BY 日期, 开始时间
            """, (start, end)).fetchall()

            insert_rows = []

            for source in rows:

                row = dict(source)

                original_date = date.fromisoformat(
                    row["日期"]
                )

                day_offset = (
                    original_date - source_monday
                ).days

                row["日期"] = (
                    target_monday +
                    timedelta(days=day_offset)
                ).isoformat()

                values = [
                    row.get(column, "")
                    for column in COLUMNS
                ]

                insert_rows.append(
                    values + [
                        str(uuid.uuid4()),
                        self._utc_now(),
                        None,
                        "pending",
                        row.get("device_id"),
                    ]
                )

            if insert_rows:

                all_columns = COLUMNS + [
                    "cloud_id",
                    "updated_at",
                    "deleted_at",
                    "sync_status",
                    "device_id",
                ]

                fields = ",".join(
                    f'"{column}"'
                    for column in all_columns
                )

                placeholders = ",".join(
                    "?" for _ in all_columns
                )

                conn.executemany(
                    f"""
                    INSERT INTO records ({fields})
                    VALUES ({placeholders})
                    """,
                    insert_rows
                )

        return len(insert_rows)

    # -------------------------------------------------
    # 安全替换全部课程记录
    # -------------------------------------------------

    # -------------------------------------------------
    # 安全替换全部课程记录
    # -------------------------------------------------

    def replace_records(self, rows, backup=True, *, calendar=None, apply_config=None):
        """
        JSON 恢复时使用。

        先验证数据，再备份旧数据库，
        最后在一个事务中完成替换。

        保留已有的：
        - 数据库 ID
        - cloud_id
        - updated_at
        - deleted_at
        - sync_status
        - device_id

        旧版本 JSON 不包含同步字段时，
        自动补充 UUID 和待同步状态。
        """

        if not isinstance(rows, list):
            raise ValueError("课程记录格式错误，必须是列表。")

        prepared = []
        used_cloud_ids = set()

        now = self._utc_now()

        all_columns = COLUMNS + [
            "cloud_id",
            "updated_at",
            "deleted_at",
            "sync_status",
            "device_id",
        ]

        for index, row in enumerate(rows):

            if not isinstance(row, dict):
                raise ValueError(
                    f"第 {index + 1} 条课程记录格式错误。"
                )

            values = [
                row.get(column, "")
                for column in COLUMNS
            ]

            record_id = row.get("id")

            if record_id is not None:

                try:
                    record_id = int(record_id)
                except (TypeError, ValueError):
                    raise ValueError(
                        f"第 {index + 1} 条记录的 ID 无效。"
                    )

                if record_id <= 0:
                    raise ValueError(
                        f"第 {index + 1} 条记录的 ID 无效。"
                    )

            # 保留原 UUID；旧 JSON 没有 UUID 时生成新 UUID
            cloud_id = row.get("cloud_id")

            if not cloud_id:
                cloud_id = str(uuid.uuid4())
            else:
                cloud_id = str(cloud_id).strip()

            if not cloud_id:
                cloud_id = str(uuid.uuid4())

            if cloud_id in used_cloud_ids:
                raise ValueError(
                    f"第 {index + 1} 条记录的 cloud_id 重复。"
                )

            used_cloud_ids.add(cloud_id)

            updated_at = row.get("updated_at") or now

            deleted_at = row.get("deleted_at")

            sync_status = row.get("sync_status") or "pending"

            device_id = row.get("device_id")

            prepared.append((
                record_id,
                values + [
                    cloud_id,
                    updated_at,
                    deleted_at,
                    sync_status,
                    device_id,
                ]
            ))

        if calendar is not None:
            events, exceptions = validate_calendar(*calendar)
        # 在破坏旧数据前创建快照
        if backup:
            self.create_backup()

        fields = ",".join(
            f'"{column}"'
            for column in all_columns
        )

        placeholders = ",".join(
            "?" for _ in all_columns
        )

        normal_sql = f"""
            INSERT INTO records ({fields})
            VALUES ({placeholders})
        """

        with_id_sql = f"""
            INSERT INTO records (id, {fields})
            VALUES (?, {placeholders})
        """

        with self.connect() as conn:

            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM records")

            for record_id, values in prepared:

                if record_id is None:

                    conn.execute(
                        normal_sql,
                        values
                    )

                else:

                    conn.execute(
                        with_id_sql,
                        [record_id] + values
                    )

            if calendar is not None:
                conn.execute("DELETE FROM calendar_event_exceptions")
                conn.execute("DELETE FROM calendar_events")
                self._insert_events(conn, "calendar_events", FIELDS, events)
                self._insert_events(conn, "calendar_event_exceptions", EX_FIELDS, exceptions)
            if apply_config:
                apply_config()
        return len(prepared)

    @staticmethod
    def _install_calendar(conn):
        conn.execute("""CREATE TABLE calendar_events (
            id TEXT PRIMARY KEY NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
            start_at TEXT NOT NULL, end_at TEXT NOT NULL CHECK(end_at > start_at),
            all_day INTEGER NOT NULL CHECK(all_day IN (0,1)), category TEXT NOT NULL,
            color TEXT, timezone TEXT NOT NULL, reminder_minutes INTEGER,
            recurrence_rule TEXT, recurrence_until TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT)""")
        conn.execute("""CREATE TABLE calendar_event_exceptions (
            event_id TEXT NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
            occurrence_start TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('skip','override')),
            override_data TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(event_id, occurrence_start))""")
        for field in ("start_at", "end_at", "recurrence_until"):
            conn.execute(f"CREATE INDEX idx_events_{field} ON calendar_events(deleted_at, {field})")

    @staticmethod
    def _insert_events(conn, table, fields, rows):
        placeholders = ",".join(":" + f for f in fields)
        conn.executemany(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({placeholders})", rows)

    def save_event(self, values, event_id=None):
        now = self._utc_now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if event_id:
                old = conn.execute("SELECT * FROM calendar_events WHERE id=? AND deleted_at IS NULL",
                                   (event_id,)).fetchone()
                if not old:
                    raise ValueError("日程不存在或已删除")
                row = dict(old)
            else:
                row = dict.fromkeys(FIELDS)
                row.update(id=str(uuid.uuid4()), created_at=now, description="", timezone="local",
                           category="personal", all_day=0)
            if set(values) - set(FIELDS[1:12]):
                raise ValueError("未知日程字段")
            row.update(values)
            row["updated_at"] = now
            row = validate_event(row)
            if event_id:
                assignments = ",".join(f"{f}=:{f}" for f in FIELDS[1:])
                conn.execute(f"UPDATE calendar_events SET {assignments} WHERE id=:id", row)
            else:
                self._insert_events(conn, "calendar_events", FIELDS, [row])
            return row["id"]

    def delete_event(self, event_id):
        with self.connect() as conn:
            conn.execute("""UPDATE calendar_events SET deleted_at=?, updated_at=?
                            WHERE id=? AND deleted_at IS NULL""",
                         (self._utc_now(), self._utc_now(), event_id))

    def calendar_sources(self, first=None, last=None, reminders=False):
        sql = "SELECT * FROM calendar_events WHERE deleted_at IS NULL"
        params = ()
        if first is not None:
            sql += " AND (recurrence_rule IS NOT NULL OR (start_at < ? AND end_at > ?))"
            params = ((last + timedelta(days=1)).isoformat(), first.isoformat()+"T00:00")
        if reminders:
            sql += """ AND (reminder_minutes IS NOT NULL OR EXISTS (
                    SELECT 1 FROM calendar_event_exceptions x
                    WHERE x.event_id=calendar_events.id AND x.action='override'))"""
        with self.connect() as conn:
            conn.execute("BEGIN")
            events = [dict(r) for r in conn.execute(sql, params)]
            exceptions = {}
            for row in conn.execute("SELECT * FROM calendar_event_exceptions"):
                exceptions.setdefault(row["event_id"], []).append(dict(row))
        return [(event, exceptions.get(event["id"], [])) for event in events]

    def events_between(self, first, last):
        items = [item for event, exceptions in self.calendar_sources(first, last)
                 for item in occurrences(event, exceptions, first, last)]
        return sorted(items, key=lambda item: item["start_at"])

    def change_occurrence(self, event_id, original, scope, values=None):
        """单次变更写例外；截断和拆分系列在同一事务完成。"""
        now = self._utc_now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = conn.execute("SELECT * FROM calendar_events WHERE id=? AND deleted_at IS NULL",
                                  (event_id,)).fetchone()
            if not source or not source["recurrence_rule"] or scope not in ("one", "future", "all"):
                raise ValueError("重复系列不可用")
            base = dict(source)
            instant = datetime.fromisoformat(original)
            cutoff = instant.date()
            anchor = datetime.fromisoformat(base["start_at"])
            rule = parse_rule(base["recurrence_rule"])
            if (instant.time() != anchor.time() or not matches(anchor.date(), cutoff, rule)
                    or (base["recurrence_until"] and cutoff > date.fromisoformat(base["recurrence_until"]))):
                raise ValueError("此日期已不属于当前系列，请刷新日历")
            if values is not None:
                if set(values) - set(FIELDS[1:12]):
                    raise ValueError("日程字段无效")
                candidate = dict(base, **values)
                if scope != "all":
                    duration = datetime.fromisoformat(base["end_at"]) - anchor
                    if "start_at" not in values:
                        candidate["start_at"] = original
                    if "end_at" not in values:
                        candidate["end_at"] = (instant + duration).isoformat(timespec="minutes")
                if scope == "one":
                    candidate["recurrence_until"] = None
                changed = validate_event(candidate)
                same_rule = parse_rule(changed["recurrence_rule"]) == rule
            if scope == "one":
                patch = None
                if values is not None:
                    patch = json.dumps({k: changed[k] for k in FIELDS[1:10]}, ensure_ascii=False)
                conn.execute("INSERT OR REPLACE INTO calendar_event_exceptions VALUES (?,?,?,?,?)",
                             (event_id, original, "skip" if patch is None else "override", patch, now))
                conn.execute("UPDATE calendar_events SET updated_at=? WHERE id=?", (now, event_id))
                return
            if scope == "all" or cutoff <= date.fromisoformat(base["start_at"][:10]):
                if values is None:
                    conn.execute("UPDATE calendar_events SET deleted_at=?,updated_at=? WHERE id=?",
                                 (now, now, event_id))
                else:
                    changed["updated_at"] = now
                    conn.execute("UPDATE calendar_events SET " + ",".join(f"{k}=:{k}" for k in FIELDS[1:])
                                 + " WHERE id=:id", changed)
                    if changed["start_at"] != base["start_at"] or not same_rule:
                        conn.execute("DELETE FROM calendar_event_exceptions WHERE event_id=?", (event_id,))
                return
            conn.execute("UPDATE calendar_events SET recurrence_until=?,updated_at=? WHERE id=?",
                         ((cutoff-timedelta(days=1)).isoformat(), now, event_id))
            if values is not None:
                changed.update(id=str(uuid.uuid4()), created_at=now, updated_at=now)
                self._insert_events(conn, "calendar_events", FIELDS, [changed])
                if same_rule and changed["start_at"] == original:
                    conn.execute("UPDATE calendar_event_exceptions SET event_id=? "
                                 "WHERE event_id=? AND occurrence_start>?", (changed["id"], event_id, original))
            conn.execute("DELETE FROM calendar_event_exceptions WHERE event_id=? AND occurrence_start>=?",
                         (event_id, original))

    def series(self, event_id):
        with self.connect() as conn:
            return dict(conn.execute("SELECT * FROM calendar_events WHERE id=?", (event_id,)).fetchone())

    def backup_tables(self):
        with self.connect() as conn:
            conn.execute("BEGIN")
            return {table: [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]
                    for table in ("records", "calendar_events", "calendar_event_exceptions")}
