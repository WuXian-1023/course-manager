# -*- coding: utf-8 -*-
"""Kivy Android course manager. Offline-first; business rules ported from the supplied PySide6 source."""
from datetime import date, datetime, time, timedelta
import os, calendar, sqlite3, json, uuid, threading, webbrowser
from io import BytesIO
from pathlib import Path

from kivy.app import App
from kivy.clock import Clock
from kivy.metrics import dp
from kivy.core.window import Window
from kivy.core.text import LabelBase
from kivy.uix.boxlayout import BoxLayout
from kivy.graphics import Color, RoundedRectangle, Line
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.effects.scroll import ScrollEffect
from kivy.effects.dampedscroll import DampedScrollEffect
from kivy.uix.widget import Widget
from kivy.uix.label import Label
from kivy.uix.image import Image
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.spinner import Spinner
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.utils import platform

from calendar_view import CalendarView
from updater import APP_VERSION, check_github_release, is_newer_version
from ai import AIClient
from ui_graphics import (
    CalendarDay,
    HeroBanner,
    VectorIconBadge, button_symbol,
    FloatingNavBar,
    BottomNavTab,
    SalaryBreakdownBar,
    get_subject_color,
)

# 中文字体：优先使用项目内字体，保证 WSL 与 Android 打包后显示一致。
BASE_DIR = Path(__file__).resolve().parent
CHINESE_FONT_PATH = BASE_DIR / "fonts" / "NotoSansCJK-Regular.ttc"
TITLE_FONT_PATH = BASE_DIR / "assets" / "title.ttf"
if TITLE_FONT_PATH.exists():
    LabelBase.register(name="TitleFont", fn_regular=str(TITLE_FONT_PATH))
else:
    # 没有提供标题字体时，使用系统中文字体并加粗。
    TITLE_FONT_PATH = None

if CHINESE_FONT_PATH.exists():
    LabelBase.register(name="ChineseFont", fn_regular=str(CHINESE_FONT_PATH))
    # Kivy 默认控件字体别名也指向中文字体，避免 Button/Popup 等漏设 font_name。
    LabelBase.register(name="Roboto", fn_regular=str(CHINESE_FONT_PATH))
else:
    print("警告：未找到 fonts/NotoSansCJK-Regular.ttc，中文可能显示为方框。")

from database import Database, COLUMNS
from restore_validation import restore_preview, restore_backup
from calculations import (
    calculate_one_record, salary_for_month, parse_date, parse_time, number_or_none,
    load_holidays, save_holidays, set_holidays, DEFAULT_HOLIDAYS
)

SUBJECTS = ["数学","语文","英语","物理","化学","生物","历史","地理","政治","道德与法治","科学","信息技术","其他"]
GRADES = [f"{i}年级" for i in range(1,13)]
LOCATIONS = ["实验中学","市二中"]
WEEKDAYS = ["周一","周二","周三","周四","周五","周六","周日"]


# ---------- 统一主题 ----------
COLORS = {
    # 主色：清爽蓝；强调色只用于状态和关键操作。
    "primary": (0.16, 0.43, 0.82, 1),
    "primary_dark": (0.10, 0.29, 0.58, 1),
    "primary_light": (0.91, 0.95, 1.00, 1),
    "background": (0.955, 0.968, 0.985, 1),
    "surface": (1, 1, 1, 1),
    "text": (0.12, 0.17, 0.25, 1),
    "text_secondary": (0.43, 0.49, 0.58, 1),
    "border": (0.88, 0.91, 0.95, 1),
    "success": (0.10, 0.58, 0.43, 1),
    "danger": (0.80, 0.27, 0.30, 1),
    "warning": (0.90, 0.61, 0.16, 1),
}


def course_hours(row):
    """历史记录缺少总课时时使用原有计算器。"""
    try:
        value = number_or_none(row.get("总课时"))
        return value if value is not None else calculate_one_record(row)["总课时"]
    except (ValueError, TypeError):
        return None


def course_start(row):
    try:
        return parse_time(row.get("开始时间"))
    except ValueError:
        return time.min


def sorted_courses(rows, field="日期", descending=True):
    """先排日期，稳定排序让同名、同课时记录保持最近在前。"""
    def timestamp(row):
        try:
            return parse_date(row.get("日期")), course_start(row)
        except ValueError:
            return date.min, time.min

    ordered = sorted(rows, key=timestamp, reverse=descending if field == "日期" else True)
    if field == "学生":
        ordered.sort(key=lambda r: (str(r.get("学生姓名") or "").strip().casefold()),
                     reverse=descending)
    elif field == "课时":
        def hours_key(row):
            hours = course_hours(row)
            return hours is None, (hours or 0) * (-1 if descending else 1)
        ordered.sort(key=hours_key)
    return ordered


def month_cells(year, month):
    weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)
    if len(weeks) == 4:
        weeks.append([0] * 7)
    return [day for week in weeks for day in week]


def shift_month(day, delta):
    year, offset = divmod(day.year * 12 + day.month - 1 + delta, 12)
    month = offset + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def group_courses(rows):
    days = {}
    for row in rows:
        if row.get("deleted_at") is None:
            days.setdefault(parse_date(row["日期"]), []).append(row)
    for lessons in days.values():
        lessons.sort(key=course_start)
    return days


def hours_adjusted(row):
    fields = ("正常课时", "三倍课时", "总课时")
    auto = calculate_one_record({**row, **dict.fromkeys(fields)})
    return any(row[key] != auto[key] for key in fields)


def app_data_dir():
    if platform == "android":
        from android.storage import app_storage_path
        return app_storage_path()
    return str(Path.home() / ".course_manager")


# ---------- 轻量卡片与现代按钮 ----------
class Surface(BoxLayout):
    def __init__(self, bg=(1, 1, 1, 1), radius=16, **kwargs):
        super().__init__(**kwargs)
        self._surface_bg = bg
        self._surface_radius = dp(radius)
        with self.canvas.before:
            self._surface_color = Color(*bg)
            self._surface_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self._surface_radius])
        self.bind(pos=self._sync_surface, size=self._sync_surface)

    def _sync_surface(self, *_):
        self._surface_rect.pos = self.pos
        self._surface_rect.size = self.size


class Field(BoxLayout):
    def __init__(self, caption, value="", hint="", **kwargs):
        super().__init__(
            orientation="vertical",
            size_hint_y=None,
            height=dp(68),
            spacing=dp(3),
            **kwargs
        )

        self.add_widget(Label(
            text=caption,
            font_name="ChineseFont",
            font_size="12sp",
            size_hint_y=None,
            height=dp(20),
            halign="left",
            valign="middle",
            color=COLORS["text_secondary"]
        ))

        self.input = TextInput(
            text=str(value),
            hint_text=hint,
            font_name="ChineseFont",
            font_size="15sp",
            multiline=False,
            size_hint_y=None,
            height=dp(42),
            padding=(dp(12), dp(9)),
            background_normal="",
            background_active="",
            background_color=(0.965, 0.975, 0.99, 1),
            foreground_color=COLORS["text"],
            cursor_color=COLORS["primary"],
        )

        self.add_widget(self.input)

    @property
    def text(self):
        return self.input.text.strip()


class StudentNamesField(BoxLayout):
    """按学生人数动态创建姓名输入框。"""
    def __init__(self, count=1, **kwargs):
        super().__init__(orientation="vertical", size_hint_y=None, spacing=dp(5), **kwargs)
        self.inputs = []
        self.caption = Label(
            text="学生姓名", font_name="ChineseFont", font_size="12sp",
            size_hint_y=None, height=dp(20), halign="left", valign="middle",
            color=COLORS["text_secondary"]
        )
        self.add_widget(self.caption)
        self.input_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(5))
        self.input_box.bind(minimum_height=self.input_box.setter("height"))
        self.add_widget(self.input_box)
        self.set_count(count)

    def set_count(self, count, names=None):
        try:
            count = max(1, min(50, int(count)))
        except (TypeError, ValueError):
            count = 1
        if names is None:
            names = [field.text.strip() for field in self.inputs]
        else:
            names = list(names)
        self.input_box.clear_widgets()
        self.inputs = []
        for index in range(count):
            value = names[index] if index < len(names) else ""
            field = TextInput(
                text=value,
                hint_text=f"请输入第 {index + 1} 位学生姓名",
                font_name="ChineseFont", font_size="15sp", multiline=False,
                size_hint_y=None, height=dp(42), padding=(dp(12), dp(9)),
                background_normal="", background_active="",
                background_color=(0.97, 0.98, 1, 1),
                foreground_color=COLORS["text"], cursor_color=COLORS["primary"]
            )
            self.inputs.append(field)
            self.input_box.add_widget(field)
        self.height = dp(25 + count * 47)

    @property
    def text(self):
        return "、".join(field.text.strip() for field in self.inputs if field.text.strip())

    @text.setter
    def text(self, value):
        if isinstance(value, (list, tuple)):
            names = [str(item).strip() for item in value]
        else:
            names = [part.strip() for part in str(value or "").replace("，", "、").replace(",", "、").split("、") if part.strip()]
        self.set_count(max(1, len(names)), names)


class SelectField(BoxLayout):
    def __init__(self, caption, values, selected=None, **kwargs):
        super().__init__(
            orientation="vertical",
            size_hint_y=None,
            height=dp(68),
            spacing=dp(3),
            **kwargs
        )

        self.add_widget(Label(
            text=caption,
            font_name="ChineseFont",
            font_size="12sp",
            size_hint_y=None,
            height=dp(20),
            halign="left",
            color=COLORS["text_secondary"]
        ))

        self.input = Spinner(
            text=selected or values[0],
            values=values,
            font_name="ChineseFont",
            font_size="15sp",
            size_hint_y=None,
            height=dp(42),
            background_normal="",
            background_color=(0.93, 0.96, 1, 1),
            color=COLORS["primary_dark"]
        )

        self.add_widget(self.input)

    @property
    def text(self):
        return self.input.text



# ---------- 滚动式时间选择器 ----------

class WheelColumn(ScrollView):
    """上下滚动选择数字，停止滚动后自动对齐到最近的一项。"""

    def __init__(self, values, selected=0, **kwargs):
        super().__init__(
            do_scroll_x=False,
            do_scroll_y=True,
            bar_width=0,
            scroll_type=["bars", "content"],
            **kwargs
        )
        self.values = list(values)
        self.row_height = dp(48)
                # 时间滚轮浅蓝白色背景
        with self.canvas.before:
            Color(0.94, 0.97, 1.00, 1)
            self.wheel_bg = RoundedRectangle(
                pos=self.pos,
                size=self.size,
                radius=[dp(12)]
            )

        self.bind(pos=self._sync_wheel_bg, size=self._sync_wheel_bg)
        self.selected_index = 0

        self.grid = GridLayout(
            cols=1,
            spacing=0,
            size_hint_y=None
        )
        self.grid.bind(minimum_height=self.grid.setter("height"))

        # 上下留白，使第一项和最后一项也能滚到中间。
        self.grid.add_widget(Widget(size_hint_y=None, height=dp(48)))

        for value in self.values:
            lbl = Label(
                text=str(value),
                font_name="ChineseFont",
                font_size="20sp",
                color=(.25, .32, .43, 1),
                size_hint_y=None,
                height=self.row_height
            )
            self.grid.add_widget(lbl)

        self.grid.add_widget(Widget(size_hint_y=None, height=dp(48)))
        self.add_widget(self.grid)

        self.bind(on_scroll_stop=self.snap_to_nearest)

        Clock.schedule_once(
            lambda dt: self.set_selected(selected), 0.2
        )

    def _sync_wheel_bg(self, *_):
        self.wheel_bg.pos = self.pos
        self.wheel_bg.size = self.size


    def set_selected(self, value):
        try:
            index = self.values.index(value)
        except ValueError:
            index = 0

        self.selected_index = index
        self.scroll_to_index(index)

    def scroll_to_index(self, index):
        if not self.values:
            return

        index = max(0, min(index, len(self.values) - 1))
        self.selected_index = index

        def update_scroll(dt):
            max_scroll = self.grid.height - self.height

            if max_scroll <= 0:
                self.scroll_y = 1
                return

            # 每一项在内容区域中的中心位置。
            center = dp(48) + index * self.row_height + self.row_height / 2
            offset = center - self.height / 2

            self.scroll_y = max(
                0,
                min(1, 1 - offset / max_scroll)
            )

        Clock.schedule_once(update_scroll, 0)

    def snap_to_nearest(self, *_):
        if not self.values:
            return

        max_scroll = self.grid.height - self.height
        if max_scroll <= 0:
            return

        offset = (1 - self.scroll_y) * max_scroll
        center = offset + self.height / 2

        index = round(
            (center - dp(48) - self.row_height / 2)
            / self.row_height
        )

        index = max(0, min(index, len(self.values) - 1))
        self.scroll_to_index(index)

    @property
    def selected_value(self):
        return self.values[self.selected_index]


class TimeField(BoxLayout):
    """外观与原 Field 接近，但点击后打开滚动时间选择器。"""

    def __init__(self, caption, value, callback, **kwargs):
        super().__init__(
            orientation="vertical",
            size_hint_y=None,
            height=dp(72),
            spacing=dp(3),
            **kwargs
        )

        self.add_widget(Label(
            text=caption,
            font_name="ChineseFont",
            size_hint_y=None,
            height=dp(22),
            halign="left",
            valign="middle",
            color=(.35, .40, .48, 1)
        ))

        self.input = Button(
            text=value,
            font_name="ChineseFont",
            font_size="16sp",
            size_hint_y=None,
            height=dp(44),
            background_normal="",
            background_down="",
            background_color=(.965, .975, .99, 1),
            color=(.12, .16, .23, 1)
        )
        self.input.bind(
            on_release=lambda *_: callback(self)
        )
        self.add_widget(self.input)

    @property
    def text(self):
        return self.input.text.strip()



# ---------- 日历日期输入框 ----------

class DateField(BoxLayout):
    def __init__(self, caption, value, callback, **kwargs):
        super().__init__(
            orientation="vertical",
            size_hint_y=None,
            height=dp(72),
            spacing=dp(3),
            **kwargs
        )

        self.add_widget(Label(
            text=caption,
            font_name="ChineseFont",
            size_hint_y=None,
            height=dp(22),
            halign="left",
            valign="middle",
            color=(.35, .40, .48, 1)
        ))

        self.input = Button(
            text=value,
            font_name="ChineseFont",
            font_size="16sp",
            size_hint_y=None,
            height=dp(44),
            background_normal="",
            background_down="",
            background_color=(.965, .975, .99, 1),
            color=(.12, .16, .23, 1)
        )

        self.input.bind(
            on_release=lambda *_: callback(self)
        )

        self.add_widget(self.input)

    @property
    def text(self):
        return self.input.text.strip()




class AutoLabel(Label):
    def __init__(self, fixed_height=False, **kwargs):
        self.fixed_height = fixed_height

        super().__init__(**kwargs)

        self.bind(
            width=self._update_text_size
        )

        if not fixed_height:
            self.bind(
                texture_size=self._update_height
            )

        self._update_text_size()

    def _update_text_size(self, *_):
        self.text_size = (self.width, None)

    def _update_height(self, *_):
        self.height = self.texture_size[1]





class CourseApp(App):
    title = "课程记录与工资管理"
    def build(self):
        os.makedirs(app_data_dir(), exist_ok=True)
        self.db = Database(os.path.join(app_data_dir(), "course_manager.db"))
        self.ai_client = AIClient(provider="cloud")
        self.templates_path = os.path.join(app_data_dir(), "CourseTemplate.json")
        self.holidays_path = os.path.join(app_data_dir(), "holidays.json")
        self.templates = self.load_templates()

        # Android 使用系统文件选择器读取用户主动选择的 Excel 文件（无需广泛存储权限）。
        # Android 系统文件选择器请求编号，必须互不重复
        self._excel_picker_request_code = 7312  # 选择 Excel 导入文件
        self._json_picker_request_code = 7313  # 选择 JSON 恢复文件
        self._save_picker_request_code = 7314  # 保存 Excel / JSON 文件

        # 暂存等待写入系统文件的内容
        self._pending_save_bytes = None
        self._pending_save_filename = ""
        self._pending_save_title = ""
        if platform == "android":
            try:
                from android import activity
                activity.bind(on_activity_result=self._on_android_activity_result)
            except Exception as exc:
                print(f"Excel 文件选择器初始化失败：{exc}")

        # 节假日配置保存在应用私有目录，不随程序更新覆盖。
        try:
            self.holidays = load_holidays(self.holidays_path)
        except Exception as exc:
            print(f"节假日配置读取失败，暂时沿用默认节假日：{exc}")
            self.holidays = set(DEFAULT_HOLIDAYS)
        set_holidays(self.holidays)

        Window.clearcolor = COLORS["background"]
        self.sm = ScreenManager()

        # 启动 Loading 页面
        splash = Screen(name="splash")
        splash.add_widget(self.splash_content())
        self.sm.add_widget(splash)

        # 应用功能页面
        for name, title in [
            ("home", "首页"),
            ("add", "课程录入"),
            ("records", "课程记录"),
            ("calendar", "日历/课表"),
            ("templates", "课程模板"),
            ("salary", "工资统计"),
            ("export", "导出/备份"),
            ("ai", "AI 助手")
        ]:
            screen = Screen(name=name)
            screen.add_widget(self.page_shell(title, name))
            if name == "calendar":
                screen.bind(on_pre_leave=self.calendar_view.stop)
            self.sm.add_widget(screen)

        self.sm.current = "splash"

        # 启动后进行一次数据库健康检查和快照；之后每 24 小时备份一次。
        Clock.schedule_once(self._startup_maintenance, 2)
        Clock.schedule_interval(self._scheduled_backup, 24 * 60 * 60)

        # 启动后在后台检查 GitHub Releases；网络失败不会影响离线使用。
        Clock.schedule_once(lambda dt: self.check_for_updates(silent=True), 8)

        # 显示启动图片约 2 秒后进入首页
        Clock.schedule_once(
            lambda dt: self.go("home"),
            5
        )

        from calendar_reminders import Reminders
        self.reminders = Reminders(self)
        Clock.schedule_once(self.reminders.refresh, 1)
        self.reminder_timer = Clock.schedule_interval(self.reminders.tick, 20)
        Clock.schedule_once(self.notification_day, 5.5)
        return self.sm

    def notification_day(self, *_):
        if platform == "android" and self.reminders.native:
            intent = self.reminders.activity.getIntent()
            stamp = intent.getStringExtra("calendar_day")
            if stamp:
                intent.removeExtra("calendar_day")
                try:
                    self.calendar_day = date.fromisoformat(stamp)
                except ValueError:
                    return
                self.go("calendar")

    def on_pause(self):
        return True

    def on_resume(self):
        self.reminders.refresh()
        self.notification_day()

    def on_stop(self):
        if hasattr(self, "reminder_timer"):
            self.reminder_timer.cancel()
            self.calendar_view.stop()

    def _startup_maintenance(self, *_):
        """启动后检查数据库并创建快照；失败不影响离线使用。"""
        try:
            check = self.db.integrity_check()
            if check != "ok":
                print(f"数据库完整性检查未通过：{check}")
                return
            backup_path = self.db.create_backup(keep=20)
            print(f"数据库启动备份完成：{backup_path}")
        except Exception as exc:
            print(f"数据库启动检查/备份失败：{exc}")

    def _scheduled_backup(self, *_):
        """每 24 小时创建一次数据库快照。"""
        try:
            check = self.db.integrity_check()
            if check != "ok":
                print(f"跳过自动备份：数据库完整性检查结果为 {check}")
                return
            backup_path = self.db.create_backup(keep=20)
            print(f"定期数据库备份完成：{backup_path}")
        except Exception as exc:
            print(f"定期数据库备份失败：{exc}")

    def save_holiday_config(self):
        """保存通过日历选择的节假日日期。"""
        try:
            raw = self.holiday_field.text
            values = [x.strip() for x in raw.replace("，", ",").replace("、", ",").split(",") if x.strip()]
            holidays = {parse_date(x) for x in values}
            save_holidays(holidays, self.holidays_path)
            self.holidays = holidays
            set_holidays(holidays)
            self.notice("保存成功", f"已保存 {len(holidays)} 个节假日。后续工资计算将使用新配置。")
        except Exception as exc:
            self.notice("节假日保存失败", str(exc))

    def open_holiday_calendar(self, *_):
        """多选日历：点击日期可添加/取消节假日。"""
        selected_dates = set(self.holidays)
        anchor = min(selected_dates) if selected_dates else date.today()
        state = {"year": anchor.year, "month": anchor.month}

        content = BoxLayout(
            orientation="vertical",
            padding=dp(10),
            spacing=dp(8)
        )

        header = BoxLayout(
            size_hint_y=None,
            height=dp(44),
            spacing=dp(8)
        )
        prev_btn = Button(
            text="", font_name="ChineseFont", font_size="25sp",
            size_hint_x=None, width=dp(48),
            background_normal="",
            background_color=COLORS["primary_light"],
            color=COLORS["primary_dark"]
        )
        month_title = Label(
            text="", font_name="ChineseFont",
            font_size="17sp", bold=True,
            color=COLORS["text"]
        )
        next_btn = Button(
            text="", font_name="ChineseFont", font_size="25sp",
            size_hint_x=None, width=dp(48),
            background_normal="",
            background_color=COLORS["primary_light"],
            color=COLORS["primary_dark"]
        )
        button_symbol(prev_btn, "previous")
        button_symbol(next_btn, "next")
        header.add_widget(prev_btn)
        header.add_widget(month_title)
        header.add_widget(next_btn)
        content.add_widget(header)

        selected_label = Label(
            text="", font_name="ChineseFont", font_size="12sp",
            size_hint_y=None, height=dp(34),
            color=COLORS["text_secondary"],
            halign="left", valign="middle"
        )
        selected_label.bind(size=lambda w, *_: setattr(w, "text_size", w.size))
        content.add_widget(selected_label)

        grid = GridLayout(
            cols=7, spacing=dp(4),
            size_hint_y=None,
            row_default_height=dp(40),
            row_force_default=True
        )
        grid.bind(minimum_height=grid.setter("height"))
        content.add_widget(grid)

        footer = BoxLayout(
            size_hint_y=None, height=dp(46), spacing=dp(8)
        )
        clear_btn = Button(
            text="清空选择", font_name="ChineseFont",
            background_normal="", background_color=(.96, .94, .94, 1),
            color=COLORS["danger"]
        )
        cancel_btn = Button(
            text="取消", font_name="ChineseFont",
            background_normal="", background_color=(.93, .95, .98, 1),
            color=COLORS["text"]
        )
        done_btn = Button(
            text="完成", font_name="ChineseFont",
            background_normal="", background_color=COLORS["primary"],
            color=(1, 1, 1, 1)
        )
        footer.add_widget(clear_btn)
        footer.add_widget(cancel_btn)
        footer.add_widget(done_btn)
        content.add_widget(footer)

        popup = Popup(
            title="选择节假日（可多选）",
            content=content,
            size_hint=(.94, None),
            height=dp(470),
            auto_dismiss=False
        )

        def refresh_selected_label():
            ordered = sorted(selected_dates)
            selected_label.text = (
                f"已选择 {len(ordered)} 天：" +
                ("、".join(d.isoformat() for d in ordered[-4:]) if ordered else "暂无")
            )

        def render_calendar():
            grid.clear_widgets()
            year, month = state["year"], state["month"]
            month_title.text = f"{year}年 {month}月"
            for name in ["一", "二", "三", "四", "五", "六", "日"]:
                grid.add_widget(Label(
                    text=name, font_name="ChineseFont", bold=True,
                    color=COLORS["text_secondary"]
                ))

            for week in calendar.Calendar(firstweekday=0).monthdayscalendar(year, month):
                for day in week:
                    if day == 0:
                        grid.add_widget(Widget())
                        continue
                    current = date(year, month, day)
                    is_selected = current in selected_dates
                    btn = Button(
                        text=str(day) + (" ✓" if is_selected else ""),
                        font_name="ChineseFont", font_size="14sp",
                        background_normal="",
                        background_down="",
                        background_color=(
                            COLORS["success"] if is_selected
                            else COLORS["primary_light"]
                        ),
                        color=(1, 1, 1, 1) if is_selected else COLORS["text"]
                    )
                    btn.bind(on_release=lambda _btn, d=current: toggle_date(d))
                    grid.add_widget(btn)
            refresh_selected_label()

        def toggle_date(chosen):
            if chosen in selected_dates:
                selected_dates.remove(chosen)
            else:
                selected_dates.add(chosen)
            render_calendar()

        def change_month(offset):
            month = state["month"] + offset
            year = state["year"]
            if month < 1:
                month, year = 12, year - 1
            elif month > 12:
                month, year = 1, year + 1
            state["year"], state["month"] = year, month
            render_calendar()

        def finish_selection(*_):
            ordered = sorted(selected_dates)
            self.holiday_field.input.text = "、".join(d.isoformat() for d in ordered)
            popup.dismiss()

        prev_btn.bind(on_release=lambda *_: change_month(-1))
        next_btn.bind(on_release=lambda *_: change_month(1))
        clear_btn.bind(on_release=lambda *_: (selected_dates.clear(), render_calendar()))
        cancel_btn.bind(on_release=lambda *_: popup.dismiss())
        done_btn.bind(on_release=finish_selection)

        render_calendar()
        popup.open()

    def splash_content(self):
        root = BoxLayout(
            orientation="vertical",
            padding=dp(0),
            spacing=dp(8)
        )

        splash_path = BASE_DIR / "assets" / "splash.png"

        if splash_path.exists():
            img = Image(
                source=str(splash_path),
                allow_stretch=True,
                keep_ratio=False
            )
            root.add_widget(img)
        else:
            root.add_widget(Label(
                text="课程记录与工资管理",
                font_name="ChineseFont",
                font_size="24sp",
                color=(.18, .39, .72, 1)
            ))

        return root

    def bottom_nav(self, current_name=None):
        """统一的悬浮式底部导航；当前页面使用柔和胶囊高亮。"""
        nav = FloatingNavBar()
        items = [
            ("home", "首页", "home"),
            ("add", "录入", "add"),
            ("list", "记录", "records"),
            ("calendar", "日历", "calendar"),
            ("salary", "工资", "salary"),
            ("ai", "AI", "ai"),
        ]
        for icon_type, title, target in items:
            tab = BottomNavTab(
                title=title,
                icon_type=icon_type,
                active=target == current_name,
                font_name="ChineseFont"
            )
            tab.bind(
                on_release=lambda *_,
                target=target: self.go(target)
            )
            nav.add_widget(tab)
        return nav

    def open_date_picker(self, field):
        """弹出月历，选择日期。"""

        try:
            selected = datetime.strptime(
                field.text, "%Y-%m-%d"
            ).date()
        except ValueError:
            selected = date.today()

        state = {
            "year": selected.year,
            "month": selected.month
        }

        content = BoxLayout(
            orientation="vertical",
            padding=dp(10),
            spacing=dp(8)
        )

        header = BoxLayout(
            size_hint_y=None,
            height=dp(42),
            spacing=dp(8)
        )

        title = Label(
            font_name="ChineseFont",
            font_size="17sp",
            bold=True,
            color=(.12, .20, .34, 1)
        )

        prev_btn = Button(
            text="", font_name="ChineseFont",
            font_size="24sp",
            size_hint_x=None,
            width=dp(48)
        )

        next_btn = Button(
            text="", font_name="ChineseFont",
            font_size="24sp",
            size_hint_x=None,
            width=dp(48)
        )

        button_symbol(prev_btn, "previous")
        button_symbol(next_btn, "next")
        header.add_widget(prev_btn)
        header.add_widget(title)
        header.add_widget(next_btn)

        content.add_widget(header)

        calendar_grid = GridLayout(
            cols=7,
            spacing=dp(3),
            size_hint_y=None,
            row_default_height=dp(38),
            row_force_default=True
        )
        calendar_grid.bind(
            minimum_height=calendar_grid.setter("height")
        )

        content.add_widget(calendar_grid)

        popup = Popup(
            title="选择上课日期",
            content=content,
            size_hint=(.92, None),
            height=dp(420)
        )

        def render_calendar():
            calendar_grid.clear_widgets()

            year = state["year"]
            month = state["month"]

            title.text = f"{year}年 {month}月"

            for day_name in ["一", "二", "三", "四", "五", "六", "日"]:
                calendar_grid.add_widget(Label(
                    text=day_name,
                    font_name="ChineseFont",
                    color=(.25, .39, .58, 1),
                    bold=True
                ))

            weeks = calendar.Calendar(
                firstweekday=0
            ).monthdayscalendar(year, month)

            for week in weeks:
                for day in week:
                    if day == 0:
                        calendar_grid.add_widget(Widget())
                        continue

                    day_btn = Button(
                        text=str(day),
                        font_name="ChineseFont",
                        font_size="15sp",
                        background_normal="",
                        background_color=(
                            (.18, .39, .72, 1)
                            if (
                                    year == selected.year
                                    and month == selected.month
                                    and day == selected.day
                            )
                            else (.94, .96, .99, 1)
                        ),
                        color=(
                            (1, 1, 1, 1)
                            if (
                                    year == selected.year
                                    and month == selected.month
                                    and day == selected.day
                            )
                            else (.15, .22, .32, 1)
                        )
                    )

                    day_btn.bind(
                        on_release=lambda btn, d=day: choose_date(d)
                    )

                    calendar_grid.add_widget(day_btn)

        def choose_date(day):
            chosen = date(
                state["year"],
                state["month"],
                day
            )

            field.input.text = chosen.isoformat()
            popup.dismiss()

        def change_month(offset):
            month = state["month"] + offset
            year = state["year"]

            if month < 1:
                month = 12
                year -= 1
            elif month > 12:
                month = 1
                year += 1

            state["year"] = year
            state["month"] = month

            render_calendar()

        prev_btn.bind(
            on_release=lambda *_: change_month(-1)
        )

        next_btn.bind(
            on_release=lambda *_: change_month(1)
        )

        render_calendar()
        popup.open()

    def page_shell(self, title, name):
        """统一页面骨架：浅灰底色、白色标题栏、内容滚动区和固定底栏。"""
        root = BoxLayout(
            orientation="vertical",
            padding=[dp(12), dp(8), dp(12), dp(8)],
            spacing=dp(9)
        )

        header = Surface(
            orientation="horizontal", size_hint_y=None, height=dp(54),
            padding=[dp(10), dp(5), dp(10), dp(5)], spacing=dp(6),
            bg=COLORS["surface"], radius=16
        )
        if name == "calendar":
            root.padding = [dp(16), dp(4), dp(16), dp(8)]
            root.add_widget(self.calendar_content())
            root.add_widget(self.bottom_nav(name))
            return root
        side_width = dp(78)
        if name != "home":
            back = Button(
                text="首页", font_name="ChineseFont", font_size="13sp",
                size_hint=(None, 1), width=side_width,
                background_normal="", background_down="",
                background_color=COLORS["primary_light"], color=COLORS["primary_dark"]
            )
            button_symbol(back, "back")
            back.bind(on_release=lambda *_: self.go("home"))
            header.add_widget(back)
        else:
            header.add_widget(Widget(size_hint_x=None, width=side_width))

        title_label = Label(
            text=title, font_name="TitleFont" if TITLE_FONT_PATH else "ChineseFont",
            font_size="19sp", bold=True, color=COLORS["text"],
            halign="center", valign="middle", size_hint_x=1
        )
        title_label.bind(size=lambda widget, size: setattr(widget, "text_size", size))
        header.add_widget(title_label)
        header.add_widget(Widget(size_hint_x=None, width=side_width))
        root.add_widget(header)

        builders = {
            "home": self.home_content,
            "add": self.add_content,
            "records": self.records_content,
            "calendar": self.calendar_content,
            "templates": self.templates_content,
            "salary": self.salary_content,
            "export": self.export_content,
            "ai": self.ai_content,
        }
        content = builders.get(name, self.export_content)()

        # 课程记录使用自己的独立滚动区域
        # 避免两个纵向 ScrollView 嵌套
        if name == "records":
            root.add_widget(content)

        else:
            sv = ScrollView(
                do_scroll_x=False,
                do_scroll_y=True,

                # 手机端手势识别
                scroll_distance=dp(10),
                scroll_timeout=200,

                # 允许惯性滚动
                effect_cls=DampedScrollEffect,

                # 滚动条
                bar_width=dp(4),
                bar_margin=dp(2),

                scroll_type=["content", "bars"],

                bar_color=(0.22, 0.48, 0.85, 0.75),

                bar_inactive_color=(
                    0.65, 0.75, 0.88, 0.25
                )
            )

            with sv.canvas.before:
                Color(*COLORS["background"])

                bg_rect = RoundedRectangle(
                    pos=sv.pos,
                    size=sv.size,
                    radius=[dp(16)]
                )

            def sync_scroll_bg(*_):
                bg_rect.pos = sv.pos
                bg_rect.size = sv.size

            sv.bind(
                pos=sync_scroll_bg,
                size=sync_scroll_bg
            )

            sv.add_widget(content)

            root.add_widget(sv)

        # 底部导航固定
        root.add_widget(
            self.bottom_nav(name)
        )

        return root


    def column(self, spacing=dp(8)):
        box = BoxLayout(orientation="vertical", spacing=spacing, size_hint_y=None)
        # ScrollView 内的纵向内容必须根据子控件总高度自动撑开，否则会被压成一条横线。
        box.bind(minimum_height=box.setter("height"))
        return box

    def button(self, text, callback, height=48, tone="blue"):
        """统一圆角按钮，按主操作/辅助/成功/危险状态区分颜色。"""
        palette = {
            "blue": (COLORS["primary"], (1, 1, 1, 1)),
            "soft": (COLORS["primary_light"], COLORS["primary_dark"]),
            "green": (COLORS["success"], (1, 1, 1, 1)),
            "red": (COLORS["danger"], (1, 1, 1, 1)),
            "gray": ((0.93, 0.95, 0.98, 1), COLORS["text_secondary"]),
        }
        bg, fg = palette.get(tone, palette["blue"])
        btn = Button(
            text=text, font_name="ChineseFont", font_size="14sp", bold=True,
            size_hint_y=None, height=dp(height),
            background_normal="", background_down="",
            background_color=(0, 0, 0, 0), color=fg,
            padding=(dp(12), dp(5))
        )
        with btn.canvas.before:
            Color(0.10, 0.18, 0.30, 0.10)
            shadow = RoundedRectangle(radius=[dp(14)])
            fill_color = Color(*bg)
            rect = RoundedRectangle(radius=[dp(14)])
            edge_color = (
                Color(1, 1, 1, 0.24)
                if tone in ("blue", "green", "red")
                else Color(0.35, 0.50, 0.70, 0.15)
            )
            border = Line(width=dp(0.8))
        def sync(*_):
            x, y = btn.pos
            width, height = btn.size
            shadow.pos = (x, y - dp(2))
            shadow.size = (width, height)
            rect.pos, rect.size = btn.pos, btn.size
            border.rounded_rectangle = (x, y, width, height, dp(14))
            shade = 0.94 if btn.state == "down" else 1.0
            fill_color.rgba = (
                bg[0] * shade,
                bg[1] * shade,
                bg[2] * shade,
                bg[3]
            )
        btn.bind(pos=sync, size=sync)
        btn.bind(state=sync)
        btn.bind(on_release=lambda *_: callback())
        for keyword, icon in (("编辑","edit"), ("删除","delete"), ("导出","export"),
                              ("百度网盘","cloud"), ("设置","settings"), ("刷新","refresh"),
                              ("检查软件更新","refresh"), ("AI 助手","ai"), ("返回","back"),
                              ("筛选","filter")):
            if keyword in text:
                button_symbol(btn, icon)
                break
        return btn

    def label(
            self,
            text,
            height=None,
            color=None,
            font_size="14sp",
            fixed_height=False
    ):
        widget = AutoLabel(
            text=text,
            font_name="ChineseFont",
            font_size=font_size,
            size_hint_y=None,
            color=color or COLORS["text"],
            halign="left",
            valign="middle",
            padding=(dp(4), dp(4)),
            fixed_height=fixed_height
        )

        if height is not None:
            widget.height = dp(height)
            widget.fixed_height = True

        return widget

    def go(self, name):
        """统一页面跳转。"""

        # 点击底部 AI 直接打开智能助手
        if name == "ai":

            self.open_course_ai()

            return

        self.sm.current = name

        if name == "home":

            self.refresh_home_stats()

        elif name == "records":

            self.refresh_records()

        elif name == "calendar":

            self.refresh_calendar()

        elif name == "salary":
            self.refresh_salary()

        elif name == "templates":

            self.refresh_templates()


    def refresh_home_stats(self):
        """重新读取数据库并更新首页课程统计数字。"""
        try:
            total = len(self.db.get_records())
            today = date.today()
            month_count = len(self.db.get_month_records(today.year, today.month))
        except Exception as exc:
            print(f"首页课程统计刷新失败：{exc}")
            return

        if hasattr(self, "home_total_label"):
            self.home_total_label.text = str(total)
        if hasattr(self, "home_month_label"):
            self.home_month_label.text = str(month_count)


    def notice(self, title, message):
        """延迟到当前事件处理结束后再创建弹窗，避免 Kivy Builder 重入。"""
        title_text = str(title)
        message_text = str(message)
        Clock.schedule_once(
            lambda _dt: self._show_notice(title_text, message_text),
            0
        )

    def _show_notice(self, title, message):
        """根据提示类型显示蓝白薄荷绿风格弹窗。"""

        title_text = str(title)

        # 按提示内容识别弹窗类型
        if any(word in title_text for word in (
            "失败", "错误", "无法", "异常"
        )):
            tone = "error"
        elif any(word in title_text for word in (
            "成功", "完成", "已保存", "已更新", "导入完成",
            "导出成功", "备份成功", "恢复完成", "统计完成"
        )):
            tone = "success"
        elif any(word in title_text for word in (
            "警告", "确认", "删除", "恢复", "注意"
        )):
            tone = "warning"
        else:
            tone = "info"

        palette = {
            "info": {
                "background": (0.92, 0.96, 1.00, 1),
                "separator": (0.40, 0.65, 0.88, 1),
                "button": (0.25, 0.48, 0.78, 1),
            },
            "success": {
                "background": (0.90, 0.97, 0.93, 1),
                "separator": (0.40, 0.72, 0.59, 1),
                "button": (0.20, 0.62, 0.48, 1),
            },
            "warning": {
                "background": (1.00, 0.97, 0.88, 1),
                "separator": (0.88, 0.70, 0.34, 1),
                "button": (0.76, 0.57, 0.20, 1),
            },
            "error": {
                "background": (1.00, 0.93, 0.93, 1),
                "separator": (0.85, 0.52, 0.52, 1),
                "button": (0.78, 0.30, 0.32, 1),
            },
        }

        colors = palette[tone]

        box = BoxLayout(
            orientation="vertical",
            padding=dp(14),
            spacing=dp(12)
        )

        # 信息内容独立滚动
        scroll = ScrollView(
            do_scroll_x=False,
            do_scroll_y=True,

            scroll_distance=dp(8),
            scroll_timeout=200,

            effect_cls=ScrollEffect,

            bar_width=dp(4),

            scroll_type=["content", "bars"],

            bar_color=(
                .23, .49, .82, .75
            ),

            bar_inactive_color=(
                .60, .72, .86, .25
            )
        )

        content_card = Surface(
            orientation="vertical",
            size_hint_y=None,

            padding=dp(12),

            bg=(1, 1, 1, .90),

            radius=14
        )

        content_card.bind(
            minimum_height=content_card.setter(
                "height"
            )
        )

        message_label = AutoLabel(
            text=str(message),

            font_name="ChineseFont",
            font_size="14sp",

            color=COLORS["text"],

            halign="left",
            valign="top",

            size_hint_y=None,

            line_height=1.15
        )

        content_card.add_widget(
            message_label
        )

        scroll.add_widget(content_card)

        box.add_widget(scroll)

        # 固定在弹窗底部的确定按钮
        btn = Button(
            text="确定",

            font_name="ChineseFont",
            font_size="15sp",

            bold=True,

            size_hint_y=None,
            height=dp(46),

            background_normal="",
            background_down="",

            background_color=colors["button"],

            color=(1, 1, 1, 1)
        )

        box.add_widget(btn)

        pop = Popup(
            title=title_text,

            title_font="ChineseFont",
            title_size="17sp",

            title_color=COLORS["text"],

            content=box,

            size_hint=(.90, None),

            height=min(
                dp(300),
                Window.height * .78
            ),

            auto_dismiss=False,

            background="",

            background_color=colors["background"],

            separator_color=colors["separator"]
        )

        def resize_popup(*_):

            desired_height = (
                content_card.height + dp(165)
            )

            pop.height = min(
                max(dp(240), desired_height),
                Window.height * .78
            )

        content_card.bind(
            height=resize_popup
        )

        btn.bind(
            on_release=pop.dismiss
        )

        previous = getattr(
            self,
            "_active_notice_popup",
            None
        )

        if previous is not None:
            previous.dismiss()

        self._active_notice_popup = pop

        def clear_active_notice(instance):

            if getattr(
                self,
                "_active_notice_popup",
                None
            ) is instance:

                self._active_notice_popup = None

        pop.bind(
            on_dismiss=clear_active_notice
        )

        pop.open()

        Clock.schedule_once(
            resize_popup,
            0.1
        )



    def open_course_ai(self):
        """打开统一的课程智能助手。"""
        try:
            from course_ai.panel import open_panel

            open_panel(self)

        except Exception as exc:
            self.notice(
                "AI 助手加载失败",
                str(exc)
            )

    def ai_content(self):
        """现代化 AI 助手工作台。"""

        c = self.column(dp(14))

        c.padding = [
            dp(4),
            dp(6),
            dp(4),
            dp(20)
        ]

        title_font = (
            "TitleFont"
            if TITLE_FONT_PATH
            else "ChineseFont"
        )

        # ==========================
        # AI 欢迎卡片
        # ==========================

        hero = Surface(
            orientation="vertical",

            size_hint_y=None,

            padding=[
                dp(18),
                dp(22),
                dp(18),
                dp(20)
            ],

            spacing=dp(10),

            bg=(.925, .955, 1, 1),

            radius=24
        )

        hero.bind(
            minimum_height=hero.setter("height")
        )

        # AI 图标
        icon_row = BoxLayout(
            size_hint_y=None,
            height=dp(68)
        )

        icon_row.add_widget(Widget())

        icon = VectorIconBadge(
            icon_type="ai",
            accent=(1, 1, 1, 1),
            bg=(.20, .43, .86, 1),
            size_hint=(None, None),
            size=(dp(68), dp(68)),
        )

        icon_row.add_widget(icon)

        icon_row.add_widget(Widget())

        hero.add_widget(icon_row)

        # 动态问候语
        hour = datetime.now().hour

        if 5 <= hour < 11:
            greeting = "早上好"

        elif 11 <= hour < 14:
            greeting = "中午好"

        elif 14 <= hour < 18:
            greeting = "下午好"

        else:
            greeting = "晚上好"

        greeting_label = AutoLabel(
            text=f"{greeting}，今天想查什么？",

            font_name=title_font,

            font_size="21sp",

            bold=True,

            size_hint_y=None,

            halign="center",

            color=(.10, .22, .43, 1)
        )

        hero.add_widget(greeting_label)

        hero.add_widget(
            AutoLabel(
                text="课程查询 · 课时统计 · 工资分析",

                font_name="ChineseFont",

                font_size="13sp",

                size_hint_y=None,

                halign="center",

                color=(.33, .45, .64, 1)
            )
        )

        hero.add_widget(
            Widget(
                size_hint_y=None,
                height=dp(4)
            )
        )

        hero.add_widget(
            self.button(
                "开始智能对话",
                self.open_course_ai,
                52,
                "blue"
            )
        )

        c.add_widget(hero)

        # ==========================
        # 常用功能
        # ==========================

        section = self.label(
            "常用功能",
            color=COLORS["text"],
            font_size="17sp"
        )

        section.bold = True

        c.add_widget(section)

        grid = GridLayout(
            cols=2,

            spacing=dp(10),

            size_hint_y=None,

            row_default_height=dp(62),

            row_force_default=True
        )

        grid.bind(
            minimum_height=grid.setter("height")
        )

        shortcuts = [
            ("课程日历", "calendar"),
            ("工资统计", "salary"),
            ("课程记录", "records"),
            ("录入课程", "add")
        ]

        for caption, target in shortcuts:

            grid.add_widget(
                self.button(
                    caption,
                    lambda name=target:
                    self.go(name),
                    62,
                    "soft"
                )
            )

        c.add_widget(grid)

        # ==========================
        # 推荐问题
        # ==========================

        question_card = Surface(
            orientation="vertical",

            size_hint_y=None,

            padding=dp(15),

            spacing=dp(8),

            bg=COLORS["surface"],

            radius=20
        )

        question_card.bind(
            minimum_height=question_card.setter(
                "height"
            )
        )

        question_title = self.label(
            "你可以这样问",
            color=COLORS["text"],
            font_size="16sp"
        )

        question_title.bold = True

        question_card.add_widget(
            question_title
        )

        questions = [
            "这个月的工资是多少？",
            "本月一共加班了多少课时？",
            "哪位学生的课程最多？",
            "帮我分析本月各学科的收入。",
            "上个月和这个月的工资差多少？"
        ]

        for index, question in enumerate(
            questions,
            1
        ):

            item = Surface(
                orientation="vertical",

                size_hint_y=None,

                padding=[
                    dp(10),
                    dp(7),
                    dp(10),
                    dp(7)
                ],

                bg=(.965, .975, .995, 1),

                radius=12
            )

            item.bind(
                minimum_height=item.setter(
                    "height"
                )
            )

            item.add_widget(
                self.label(
                    f"{index:02d}    {question}",

                    color=(
                        .19, .32, .52, 1
                    ),

                    font_size="13sp"
                )
            )

            question_card.add_widget(item)

        c.add_widget(question_card)

        # ==========================
        # 数据隐私说明
        # ==========================

        privacy = Surface(
            orientation="vertical",

            size_hint_y=None,

            padding=dp(13),

            spacing=dp(5),

            bg=(.90, .97, .94, 1),

            radius=16
        )

        privacy.bind(
            minimum_height=privacy.setter(
                "height"
            )
        )

        privacy.add_widget(
            self.label(
                "数据与隐私",
                color=(.08, .45, .34, 1),
                font_size="13sp"
            )
        )

        privacy.add_widget(
            self.label(
                (
                    "本机查询可离线使用。在线分析会发送问题、"
                    "近期对话及相关统计摘要，可能包含工资金额"
                    "和问题中填写的学生姓名。"
                ),

                color=(.24, .45, .39, 1),

                font_size="12sp"
            )
        )

        privacy.add_widget(
            self.label(
                "请在助手内配置模型，API Key 仅在本次运行期间保留。",

                color=(.24, .45, .39, 1),

                font_size="11sp"
            )
        )

        c.add_widget(privacy)

        return c


    def refresh_ai_status(self):
        """刷新 AI 页面上的 Provider 和接入状态。"""
        if not hasattr(self, "ai_client"):
            return

        status = self.ai_client.get_status()

        provider_names = {
            "cloud": "云端模型",
            "local": "本地模型",
        }
        provider_name = provider_names.get(
            status["provider"],
            status["provider"]
        )

        if hasattr(self, "ai_provider_label"):
            self.ai_provider_label.text = (
                "当前接口：{}".format(provider_name)
            )

        if hasattr(self, "ai_config_label"):
            self.ai_config_label.text = (
                "接入状态：{}".format(
                    "已配置" if status["configured"] else "尚未接入"
                )
            )

        if hasattr(self, "ai_status_label"):
            self.ai_status_label.text = status["message"]

    def switch_ai_provider(self, provider):
        """切换 AI 接口类型，不启动或调用模型。"""
        try:
            self.ai_client.set_provider(provider)
            self.refresh_ai_status()
        except Exception as exc:
            print("AI 接口切换失败：{}".format(exc))

    def home_content(self):
        c = self.column(dp(14))
        c.padding = [dp(4), dp(10), dp(4), dp(16)]

        title_font = "TitleFont" if TITLE_FONT_PATH else "ChineseFont"

        # 顶部欢迎横幅：标题居中，层级更清楚。
        hero = HeroBanner(
            orientation="vertical",
            padding=[dp(18), dp(17), dp(18), dp(14)],
            spacing=dp(5),
            size_hint_y=None,
            height=dp(166),
            bg=(.12, .25, .48, 1),
            radius=22
        )
        hero.add_widget(Label(
            text="COURSE  MANAGER",
            font_name="ChineseFont",
            font_size="10sp",
            bold=True,
            color=(.66, .82, 1, 1),
            halign="center",
            size_hint_y=None,
            height=dp(20)
        ))
        hero.add_widget(Label(
            text="把每一节课，都记录清楚",
            font_name=title_font,
            font_size="24sp",
            bold=True,
            color=(1, 1, 1, 1),
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(44)
        ))
        hero.add_widget(Label(
            text="课程安排  ·  课时统计  ·  工资管理",
            font_name="ChineseFont",
            font_size="14sp",
            color=(.87, .92, 1, 1),
            halign="center",
            size_hint_y=None,
            height=dp(25)
        ))
        hero.add_widget(Label(
            text="● 离线使用     ● 数据保存在本机",
            font_name="ChineseFont",
            font_size="11sp",
            color=(.69, .81, .96, 1),
            halign="center",
            size_hint_y=None,
            height=dp(20)
        ))
        c.add_widget(hero)

        try:
            total = len(self.db.get_records())
            month_count = len(self.db.get_month_records(date.today().year, date.today().month))
        except Exception:
            total = month_count = 0

        c.add_widget(self.section_title("课程概览"))

        stats = BoxLayout(size_hint_y=None, height=dp(92), spacing=dp(12))
        stat_items = [
            (
                str(total), "累计课程", (.22, .48, .86, 1),
                (.91, .95, 1, 1), "stats_all"
            ),
            (
                str(month_count), "本月课程", (.08, .62, .55, 1),
                (.89, .97, .94, 1), "stats_month"
            ),
        ]
        for value, caption, accent, tint, icon_type in stat_items:
            card, value_label = self._home_stat_card(
                value, caption, accent, tint, icon_type, title_font
            )
            if caption == "累计课程":
                self.home_total_label = value_label
            else:
                self.home_month_label = value_label
            stats.add_widget(card)
        c.add_widget(stats)

        c.add_widget(self.button(
            "AI 智能助手  ·  课程与工资分析",
            self.open_course_ai,
            54,
            "blue"
        ))

        c.add_widget(self.section_title("常用功能"))

        grid = GridLayout(
            cols=2,
            spacing=dp(12),
            size_hint_y=None,
            row_default_height=dp(94),
            row_force_default=True
        )
        grid.bind(minimum_height=grid.setter("height"))

        actions = [
            ("add", "录入课程", "add", (.20, .48, .88, 1), (.91, .95, 1, 1)),
            ("list", "课程记录", "records", (.10, .62, .56, 1), (.89, .97, .94, 1)),
            ("calendar", "日历与课表", "calendar", (.58, .40, .86, 1), (.95, .92, .99, 1)),
            ("template", "课程模板", "templates", (.92, .57, .20, 1), (1, .95, .88, 1)),
            ("salary", "工资统计", "salary", (.88, .38, .48, 1), (1, .92, .93, 1)),
            ("cloud", "导出与备份", "export", (.22, .60, .78, 1), (.89, .96, .99, 1)),
        ]
        for action in actions:
            grid.add_widget(self._home_action_card(*action, title_font=title_font))
        c.add_widget(grid)

        note = Surface(
            orientation="horizontal",
            padding=[dp(14), dp(9), dp(14), dp(9)],
            spacing=dp(10),
            size_hint_y=None,
            height=dp(76),
            bg=(.91, .95, 1, 1),
            radius=16
        )
        note.add_widget(VectorIconBadge(
            icon_type="clock",
            accent=(.25, .48, .77, 1),
            bg=(1, 1, 1, .72),
            size_hint_x=None,
            size=(dp(42), dp(42))
        ))
        note_text = BoxLayout(orientation="vertical", spacing=dp(3))
        note_text.add_widget(AutoLabel(
            text="课时规则",
            font_name=title_font,
            font_size="13sp",
            bold=True,
            color=(.18, .35, .57, 1),
            halign="left"
        ))
        note_text.add_widget(AutoLabel(
            text="40分钟/课时；周末及指定节假日17:00后按三倍课时计算。",
            font_name="ChineseFont",
            font_size="11sp",
            color=(.30, .38, .49, 1),
            halign="left"
        ))
        note.add_widget(note_text)
        c.add_widget(note)
        return c

    def _home_stat_card(self, value, caption, accent, tint, icon_type, title_font):
        """构建首页统计卡片，统一图标、数字和说明的布局。"""
        card = Surface(
            orientation="horizontal",
            padding=[dp(14), dp(9), dp(12), dp(9)],
            spacing=dp(10),
            bg=tint,
            radius=17
        )
        card.add_widget(VectorIconBadge(
            icon_type=icon_type,
            accent=accent,
            bg=(1, 1, 1, .72),
            size_hint=(None, 1),
            width=dp(48)
        ))

        info = BoxLayout(orientation="vertical", spacing=dp(1))
        value_label = AutoLabel(
            text=value,
            font_name=title_font,
            font_size="24sp",
            bold=True,
            color=accent
        )
        info.add_widget(value_label)
        info.add_widget(AutoLabel(
            text=caption,
            font_name="ChineseFont",
            font_size="12sp",
            color=(.35, .42, .53, 1)
        ))
        card.add_widget(info)
        return card, value_label

    def _home_action_card(self, icon_type, title, target, accent, tint, title_font):
        """构建首页功能入口卡片；点击仍通过统一 go 路由处理。"""
        card = Surface(
            orientation="horizontal",
            padding=[dp(13), dp(10), dp(10), dp(10)],
            spacing=dp(11),
            size_hint_y=None,
            height=dp(94),
            bg=tint,
            radius=17
        )
        card.add_widget(VectorIconBadge(
            icon_type=icon_type,
            accent=accent,
            bg=(1, 1, 1, .82),
            size_hint=(None, 1),
            width=dp(54)
        ))

        text_box = BoxLayout(orientation="vertical", spacing=dp(2))
        text_box.add_widget(Widget(size_hint_y=1))
        text_box.add_widget(AutoLabel(
            text=title,
            font_name=title_font,
            font_size="14sp",
            bold=True,
            color=(.15, .22, .34, 1),
            halign="left"
        ))
        text_box.add_widget(AutoLabel(
            text="点击进入  >",
            font_name="ChineseFont",
            font_size="10sp",
            color=accent,
            halign="left"
        ))
        text_box.add_widget(Widget(size_hint_y=1))
        card.add_widget(text_box)
        card.bind(
            on_touch_up=lambda widget, touch:
            self.go(target) if widget.collide_point(*touch.pos) else None
        )
        return card

    def section_title(self, text):
        """左对齐分组标题，配蓝色标识条，替代大面积居中标题。"""
        bar = Surface(
            orientation="horizontal", size_hint_y=None, height=dp(38),
            padding=[dp(10), dp(3), dp(8), dp(3)], spacing=dp(9),
            bg=(0.93, 0.96, 1.0, 1), radius=10
        )
        accent = Widget(size_hint_x=None, width=dp(4))
        with accent.canvas.before:
            Color(*COLORS["primary"])
            marker = RoundedRectangle(pos=accent.pos, size=accent.size, radius=[dp(2)])
        accent.bind(pos=lambda w, *_: setattr(marker, "pos", w.pos),
                    size=lambda w, *_: setattr(marker, "size", w.size))
        bar.add_widget(accent)
        bar.add_widget(Label(
            text=text, font_name="TitleFont" if TITLE_FONT_PATH else "ChineseFont",
            font_size="14sp", bold=True, color=COLORS["primary_dark"],
            halign="left", valign="middle"
        ))
        return bar

    def add_content(self):
        c = self.column(dp(6))
        c.padding = dp(6)

        # 先创建控件
        self.f_date = DateField(
            "上课日期",
            date.today().isoformat(),
            self.open_date_picker
        )

        self._course_template_map = {}
        template_labels = ["不使用模板"]
        for template in self.templates.get("weekly_templates", []):
            base = f"{template.get('student', '未命名学生')} · {template.get('subject', '未设置学科')} · {template.get('weekday', '')} {template.get('start', '')}".strip()
            label = base
            suffix = 2
            while label in self._course_template_map:
                label = f"{base} ({suffix})"
                suffix += 1
            self._course_template_map[label] = template
            template_labels.append(label)
        self.f_template = SelectField("选择学生模板（自动填入课程信息）", template_labels, "不使用模板")
        self.f_template.input.bind(text=self.on_course_template_selected)

        self.f_start = TimeField(
            "开始时间",
            "16:00",
            self.open_time_picker
        )

        self.f_end = TimeField(
            "结束时间",
            "17:00",
            self.open_time_picker
        )

        self.f_location = SelectField(
            "地点",
            LOCATIONS
        )

        self.f_count = Field(
            "学生人数",
            "1"
        )

        self.f_names = StudentNamesField(count=1)

        self.course_type_label = Label(
            text="课程类型：一对一",
            font_name="ChineseFont",
            font_size="13sp",
            bold=True,
            color=COLORS["success"],
            size_hint_y=None,
            height=dp(28),
            halign="left",
            valign="middle"
        )
        self.f_count.input.bind(text=self.on_student_count_change)

        self.f_subject = SelectField(
            "学科",
            SUBJECTS,
            "数学"
        )

        self.f_grade = SelectField(
            "年级",
            GRADES,
            "8年级"
        )

        self.f_normal = Field(
            "正常课时（留空自动计算）",
            "",
            "可手动覆盖"
        )

        self.f_triple = Field(
            "三倍课时（留空自动计算）",
            "",
            "可手动覆盖"
        )

        self.f_total = Field(
            "总课时（留空按正常+三倍×3）",
            "",
            "可手动覆盖"
        )

        self.f_teacher = Field(
            "任课老师（可选）",
            "",
            "多个老师用顿号分隔"
        )

        self.add_fields = [
            self.f_date,
            self.f_start,
            self.f_end,
            self.f_location,
            self.f_count,
            self.f_names,
            self.f_subject,
            self.f_grade,
            self.f_normal,
            self.f_triple,
            self.f_total,
            self.f_teacher,
        ]

        # 再添加到页面
        c.add_widget(self.section_title("上课信息"))
        c.add_widget(self.f_date)
        c.add_widget(self.f_template)
        c.add_widget(self.f_start)
        c.add_widget(self.f_end)
        c.add_widget(self.f_location)

        c.add_widget(self.section_title("学生信息"))
        c.add_widget(self.f_count)
        c.add_widget(self.course_type_label)
        c.add_widget(self.f_names)
        c.add_widget(self.f_subject)
        c.add_widget(self.f_grade)

        c.add_widget(self.section_title("课时与老师"))
        c.add_widget(self.f_normal)
        c.add_widget(self.f_triple)
        c.add_widget(self.f_total)
        c.add_widget(self.f_teacher)

        self.preview = self.label(
            "课时预览：填写日期和时间后保存时校验。",
            52
        )
        c.add_widget(self.preview)

        c.add_widget(
            self.button(
                "预览课时",
                self.preview_hours,
                46,
                "soft"
            )
        )

        c.add_widget(
            self.button(
                "保存课程",
                self.save_course,
                54,
                "blue"
            )
        )

        c.add_widget(
            self.button(
                "清空表单",
                self.clear_form,
                46,
                "gray"
            )
        )

        c.add_widget(
            self.label(
                "提示：1位学生为一对一，2位及以上自动归类为班课。",
                40,
                COLORS["text_secondary"],
                "12sp"
            )
        )

        self.empty_form = self.form_state()
        return c

    def on_course_template_selected(self, spinner, selected):
        """Apply a saved student template without changing the course date."""
        template = self._course_template_map.get(selected)
        if not template:
            return
        names = [part.strip() for part in str(template.get("student", "")).replace("，", "、").replace(",", "、").split("、") if part.strip()]
        count = max(1, int(template.get("student_count", len(names) or 1) or 1))
        self.f_count.input.text = str(count)
        self.f_names.set_count(count, names)
        self.f_subject.input.text = template.get("subject", self.f_subject.text)
        self.f_grade.input.text = template.get("grade", self.f_grade.text)
        self.f_teacher.input.text = "、".join(template.get("teachers", [])) if isinstance(template.get("teachers", []), list) else str(template.get("teachers", ""))
        self.f_start.input.text = template.get("start", self.f_start.text)
        self.f_end.input.text = template.get("end", self.f_end.text)
        self.f_location.input.text = template.get("location", self.f_location.text)
        # Date intentionally remains unchanged and can still be edited above.
        self.f_normal.input.text = ""
        self.f_triple.input.text = ""
        self.f_total.input.text = ""
        self.notice("已套用学生模板", "学生、年级、学科、地点、老师和上课时间已填入；日期保持原样，你仍可修改任何细节。")

    def on_student_count_change(self, instance, value):
        try:
            count = max(1, min(50, int(value or "1")))
        except ValueError:
            count = 1
        old_names = [item.text.strip() for item in self.f_names.inputs]
        self.f_names.set_count(count, old_names)
        if hasattr(self, "course_type_label"):
            if count == 1:
                self.course_type_label.text = "课程类型：一对一"
                self.course_type_label.color = COLORS["success"]
            else:
                self.course_type_label.text = f"课程类型：班课（{count}人）"
                self.course_type_label.color = COLORS["primary"]

    def preview_hours(self):
        try:
            names=[item.text.strip() for item in self.f_names.inputs if item.text.strip()]
            matched=[]
            for student in names:
                for item in self.templates.get("weekly_templates",[]):
                    if item.get("student","").strip()==student and item.get("subject","").strip()==self.f_subject.text:
                        teachers=item.get("teachers",[])
                        if isinstance(teachers,str): teachers=[x.strip() for x in teachers.replace("，","、").split("、") if x.strip()]
                        matched.extend(teachers)
            matched=list(dict.fromkeys(matched))
            teacher_text=self.f_teacher.text or "、".join(matched)
            row={"日期":self.f_date.text,"开始时间":self.f_start.text,"结束时间":self.f_end.text,
                 "正常课时":self.f_normal.text or None,"三倍课时":self.f_triple.text or None,"总课时":self.f_total.text or None}
            r=calculate_one_record(row)
            self.preview.text=f"上课 {r['上课分钟']} 分钟 | 正常 {r['正常课时']} | 三倍 {r['三倍课时']} | 总课时 {r['总课时']}"
        except Exception as e:self.notice("课时计算失败",str(e))

    def open_time_picker(self, field):
        """打开滚动式小时、分钟选择窗口。"""

        try:
            old_hour, old_minute = map(
                int, field.text.split(":")
            )
        except (ValueError, TypeError):
            old_hour, old_minute = 16, 0

        hours = [f"{i:02d}" for i in range(24)]
        minutes = [f"{i:02d}" for i in range(60)]

        current_minute = min(
            minutes,
            key=lambda x: abs(int(x) - old_minute)
        )

        content = BoxLayout(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(10)
        )

        content.add_widget(Label(
            text="选择时间",
            font_name="ChineseFont",
            font_size="19sp",
            bold=True,
            size_hint_y=None,
            height=dp(38),
            color=(.12, .20, .34, 1)
        ))

        wheels = BoxLayout(
            orientation="horizontal",
            spacing=dp(12)
        )

        hour_wheel = WheelColumn(
            hours,
            selected=f"{old_hour:02d}"
        )

        minute_wheel = WheelColumn(
            minutes,
            selected=current_minute
        )

        wheels.add_widget(hour_wheel)
        wheels.add_widget(Label(
            text=":",
            font_name="ChineseFont",
            font_size="24sp",
            size_hint_x=None,
            width=dp(20),
            color=(.12, .20, .34, 1)
        ))
        wheels.add_widget(minute_wheel)

        content.add_widget(wheels)

        actions = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(12)
        )

        popup = Popup(
            title="",
            content=content,
            size_hint=(.85, None),
            height=dp(330),
            auto_dismiss=False
        )

        cancel = Button(
            text="取消",
            font_name="ChineseFont",
            background_normal="",
            background_color=(.89, .93, .99, 1),
            color=(.16, .30, .52, 1)
        )

        confirm = Button(
            text="确定",
            font_name="ChineseFont",
            background_normal="",
            background_color=(.18, .39, .72, 1),
            color=(1, 1, 1, 1)
        )

        cancel.bind(on_release=lambda *_: popup.dismiss())

        def confirm_time(*_):
            hour = hour_wheel.selected_value
            minute = minute_wheel.selected_value

            field.input.text = f"{hour}:{minute}"
            popup.dismiss()

        confirm.bind(on_release=confirm_time)

        actions.add_widget(cancel)
        actions.add_widget(confirm)
        content.add_widget(actions)

        popup.open()




    def save_course(self):
        try:
            count=int(self.f_count.text or "1")
            if count<1: raise ValueError("学生人数必须至少为1")
            names=[item.text.strip() for item in self.f_names.inputs if item.text.strip()]
            if len(names) != count:
                raise ValueError(f"当前设置为 {count} 位学生，请填写全部 {count} 个姓名输入框。")
            matched=[]
            for student in names:
                for item in self.templates.get("weekly_templates",[]):
                    if item.get("student","").strip()==student and item.get("subject","").strip()==self.f_subject.text:
                        teachers=item.get("teachers",[])
                        if isinstance(teachers,str): teachers=[x.strip() for x in teachers.replace("，","、").split("、") if x.strip()]
                        matched.extend(teachers)
            matched=list(dict.fromkeys(matched))
            teacher_text=self.f_teacher.text or "、".join(matched)
            row={"日期":self.f_date.text,"开始时间":self.f_start.text,"结束时间":self.f_end.text,
                 "地点":self.f_location.text,"学生人数":count,"课程类型":"一对一" if count==1 else "班课",
                 "学生姓名":"、".join(names),"学科":self.f_subject.text,"年级":self.f_grade.text,
                 "正常课时":self.f_normal.text or None,"三倍课时":self.f_triple.text or None,"总课时":self.f_total.text or None,
                 "任课老师":teacher_text}
            calc=calculate_one_record(row)
            for k in ("正常课时","三倍课时","总课时"): row[k]=row[k] if row[k] not in (None,"") else calc[k]
            if getattr(self,"editing_id",None):
                self.db.update_record(self.editing_id,row)
                self.editing_id=None
                message="课程记录已更新。"
            else:
                self.db.add_record(row)
                message="课程已保存。"
            self.notice("保存成功",f"{message}\n匹配老师：{teacher_text or '未匹配'}\n正常课时：{row['正常课时']}\n三倍课时：{row['三倍课时']}\n总课时：{row['总课时']}")
            self.clear_form()
        except Exception as e:self.notice("无法保存",str(e))

    def clear_form(self):
        self.f_template.input.text = "不使用模板"
        self.editing_id=None
        self.f_date.input.text=date.today().isoformat(); self.f_start.input.text="16:00"; self.f_end.input.text="17:00"
        self.f_location.input.text = LOCATIONS[0]
        self.f_count.input.text = "1"
        self.f_names.text = ""
        self.on_student_count_change(self.f_count.input, "1")
        self.f_subject.input.text = "数学"
        self.f_grade.input.text = "8年级"
        self.f_normal.input.text = ""
        self.f_triple.input.text = ""
        self.f_total.input.text = ""
        self.f_teacher.input.text = ""
        self.empty_form = self.form_state()
        if hasattr(self, "preview"):
            self.preview.text = "课时预览：填写日期和时间后保存时校验。"

    def records_content(self):
        """课程记录页面：固定搜索栏 + 独立滚动列表。"""

        root = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=[
                dp(3),
                dp(4),
                dp(3),
                dp(4)
            ]
        )

        # ==========================
        # 搜索区域
        # ==========================

        search_card = Surface(
            orientation="vertical",
            size_hint_y=None,
            padding=dp(12),
            spacing=dp(8),
            bg=COLORS["surface"],
            radius=18
        )

        search_card.bind(
            minimum_height=search_card.setter("height")
        )

        search_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8)
        )

        self.search = TextInput(
            text="",
            hint_text="搜索学生、学科、地点或年级",
            font_name="ChineseFont",
            font_size="14sp",
            multiline=False,

            padding=[
                dp(12), dp(10),
                dp(8), dp(8)
            ],

            background_normal="",
            background_active="",

            background_color=(
                .95, .965, .99, 1
            ),

            foreground_color=COLORS["text"],

            hint_text_color=(
                .53, .60, .70, 1
            ),

            cursor_color=COLORS["primary"]
        )

        self.search.bind(
            on_text_validate=lambda *_:
            self.refresh_records()
        )

        search_row.add_widget(self.search)

        search_btn = self.button(
            "查询",
            self.refresh_records,
            46,
            "blue"
        )

        search_btn.size_hint_x = None
        search_btn.width = dp(72)

        search_row.add_widget(search_btn)

        search_card.add_widget(search_row)
        self.sort_field = "日期"
        self.sort_desc = True
        self.sort_bar = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        self.draw_sort_bar()
        search_card.add_widget(self.sort_bar)

        # ==========================
        # 统计信息
        # ==========================

        info_row = BoxLayout(
            size_hint_y=None,
            height=dp(34),
            spacing=dp(8)
        )

        self.records_count_label = Label(
            text="共 0 条课程记录",
            font_name="ChineseFont",
            font_size="13sp",
            color=COLORS["text_secondary"],
            halign="left",
            valign="middle"
        )

        self.records_count_label.bind(
            size=lambda w, *_:
            setattr(w, "text_size", w.size)
        )

        info_row.add_widget(
            self.records_count_label
        )

        reset_btn = self.button(
            "重置",
            self.reset_record_search,
            34,
            "soft"
        )

        reset_btn.size_hint_x = None
        reset_btn.width = dp(72)

        info_row.add_widget(reset_btn)

        search_card.add_widget(info_row)

        root.add_widget(search_card)

        # ==========================
        # 独立滚动区域
        # ==========================

        self.records_scroll = ScrollView(
            size_hint=(1, 1),

            do_scroll_x=False,
            do_scroll_y=True,

            scroll_distance=dp(8),
            scroll_timeout=200,

            effect_cls=ScrollEffect,

            scroll_type=["content", "bars"],

            bar_width=dp(5),
            bar_margin=dp(2),

            bar_color=(
                .20, .48, .85, .85
            ),

            bar_inactive_color=(
                .60, .72, .86, .30
            )
        )

        self.records_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,

            spacing=dp(12),

            padding=[
                dp(3),
                dp(4),
                dp(8),
                dp(20)
            ]
        )

        self.records_box.bind(
            minimum_height=self.records_box.setter(
                "height"
            )
        )

        self.records_scroll.add_widget(
            self.records_box
        )

        root.add_widget(
            self.records_scroll
        )

        self._record_rows = []
        self._record_loaded = 0
        self._record_batch_size = 20
        self._record_more_button = None

        return root


    def draw_sort_bar(self):
        self.sort_bar.clear_widgets()
        for name in ("日期", "课时", "学生"):
            active = self.sort_field == name
            arrow = " ↓" if self.sort_desc else " ↑"
            self.sort_bar.add_widget(self.button(
                name + (arrow if active else ""),
                lambda key=name: self.change_sort(key), 44, "blue" if active else "soft"
            ))

    def change_sort(self, field):
        self.sort_desc = not self.sort_desc if field == self.sort_field else field != "学生"
        self.sort_field = field
        self.draw_sort_bar()
        self.refresh_records()

    def reset_record_search(self):
        """清空搜索条件。"""

        self.search.text = ""

        self.refresh_records()


    def refresh_records(self):
        """查询记录，每次先显示20条。"""

        if not hasattr(self, "records_box"):
            return

        try:
            keyword = self.search.text.strip()

            rows = sorted_courses(self.db.get_records(keyword), self.sort_field, self.sort_desc)

        except Exception as exc:
            self.notice(
                "课程查询失败",
                str(exc)
            )
            return

        self.search.focus = False

        self.records_box.clear_widgets()

        self._record_rows = rows
        self._record_loaded = 0
        self._record_more_button = None

        self.records_count_label.text = (
            f"共 {len(rows)} 条课程记录"
        )

        if not rows:

            empty_card = Surface(
                orientation="vertical",
                size_hint_y=None,
                height=dp(180),
                padding=dp(18),
                spacing=dp(8),
                bg=COLORS["surface"],
                radius=18
            )

            empty_card.add_widget(Label(
                text="暂无课程记录",
                font_name="ChineseFont",
                font_size="18sp",
                bold=True,
                color=COLORS["text"]
            ))

            empty_card.add_widget(Label(
                text=(
                    "请尝试其他关键词"
                    if keyword else
                    "录入课程后，记录将在这里显示"
                ),
                font_name="ChineseFont",
                font_size="13sp",
                color=COLORS["text_secondary"]
            ))

            self.records_box.add_widget(
                empty_card
            )

        else:
            self.load_more_records()

        # 重新查询后回到列表顶部
        Clock.schedule_once(
            lambda dt: setattr(
                self.records_scroll,
                "scroll_y",
                1
            ),
            0
        )


    def load_more_records(self):
        """分批创建课程卡片，降低首次打开页面的压力。"""

        old_height = self.records_box.height

        old_scroll_range = max(
            0,
            old_height - self.records_scroll.height
        )

        old_offset = (
            1 - self.records_scroll.scroll_y
        ) * old_scroll_range

        keep_position = self._record_loaded > 0

        if self._record_more_button is not None:

            if self._record_more_button.parent:
                self.records_box.remove_widget(
                    self._record_more_button
                )

            self._record_more_button = None

        start = self._record_loaded

        end = min(
            start + self._record_batch_size,
            len(self._record_rows)
        )

        for row in self._record_rows[start:end]:

            card = self.create_record_card(row)

            self.records_box.add_widget(card)

        self._record_loaded = end

        remaining = len(
            self._record_rows
        ) - end

        if remaining > 0:

            self._record_more_button = self.button(
                f"加载更多 · 剩余 {remaining} 条",
                self.load_more_records,
                46,
                "soft"
            )

            self.records_box.add_widget(
                self._record_more_button
            )

        else:

            self.records_box.add_widget(
                Label(
                    text="已经到底了",
                    font_name="ChineseFont",
                    font_size="12sp",
                    color=COLORS["text_secondary"],
                    size_hint_y=None,
                    height=dp(38)
                )
            )

        if keep_position:

            batch = self._record_rows

            def restore_position(_dt):
                if self._record_rows is not batch:
                    return

                new_range = max(
                    0,
                    self.records_box.height
                    - self.records_scroll.height
                )

                if new_range > 0:

                    self.records_scroll.scroll_y = max(
                        0,
                        min(
                            1,
                            1 - old_offset / new_range
                        )
                    )

            Clock.schedule_once(
                restore_position,
                0.1
            )


    def create_record_card(self, r):
        """创建自动适应内容高度的课程卡片。"""

        card = Surface(
            orientation="vertical",

            size_hint_y=None,

            padding=[
                dp(24),
                dp(13),
                dp(15),
                dp(13)
            ],

            spacing=dp(6),

            bg=COLORS["surface"],

            radius=18
        )

        with card.canvas.before:
            Color(*get_subject_color(r.get("学科", "")))
            card._subject_bar = RoundedRectangle(
                pos=(0, 0),
                size=(0, 0),
                radius=[dp(2)]
            )

        def sync_subject_bar(widget, *_):
            widget._subject_bar.pos = (widget.x + dp(8), widget.y + dp(9))
            widget._subject_bar.size = (
                dp(4),
                max(0, widget.height - dp(18))
            )

        card.bind(pos=sync_subject_bar, size=sync_subject_bar)
        sync_subject_bar(card)

        # 卡片高度由内容决定
        card.bind(
            minimum_height=card.setter("height")
        )

        # ==========================
        # 日期与时间
        # ==========================

        date_label = self.label(
            (
                f"{r['日期']}    "
                f"{r['开始时间']} - "
                f"{r['结束时间']}"
            ),
            color=COLORS["primary"],
            font_size="14sp"
        )

        date_label.bold = True

        card.add_widget(date_label)

        # ==========================
        # 学生姓名
        # ==========================

        student_label = self.label(
            str(r.get("学生姓名") or "未填写学生"),
            color=COLORS["text"],
            font_size="18sp"
        )

        student_label.bold = True

        card.add_widget(student_label)

        # ==========================
        # 课程基本信息
        # ==========================

        try:
            count = int(
                r.get("学生人数", 1) or 1
            )
        except (TypeError, ValueError):
            count = 1

        course_type = (
            r.get("课程类型")
            or (
                "一对一"
                if count == 1
                else "班课"
            )
        )

        subject = r.get("学科") or ""
        subject_label = self.label(
            (
                f"{subject}  ·  {r.get('年级', '')}  ·  "
                f"{course_type}  ·  {count}人"
            ),
            color=get_subject_color(subject),
            font_size="13sp"
        )
        subject_label.bold = True
        card.add_widget(subject_label)

        card.add_widget(
            self.label(
                (
                    f"地点：{r.get('地点') or '未填写'}\n"
                    f"老师：{r.get('任课老师') or '未填写'}"
                ),
                color=COLORS["text_secondary"],
                font_size="13sp"
            )
        )

        # ==========================
        # 课时统计区域
        # ==========================

        hours_card = Surface(
            orientation="vertical",
            size_hint_y=None,

            padding=[
                dp(10),
                dp(7),
                dp(10),
                dp(7)
            ],

            spacing=dp(3),

            bg=(.93, .96, 1, 1),

            radius=12
        )

        hours_card.bind(
            minimum_height=hours_card.setter(
                "height"
            )
        )

        hours_card.add_widget(
            self.label(
                (
                    f"正常课时  {r.get('正常课时', 0)}"
                    f"     三倍课时  {r.get('三倍课时', 0)}"
                ),
                color=COLORS["primary_dark"],
                font_size="13sp"
            )
        )

        total_label = self.label(
            f"总课时  {r.get('总课时', 0)}",
            color=COLORS["primary"],
            font_size="15sp"
        )

        total_label.bold = True

        hours_card.add_widget(total_label)

        card.add_widget(hours_card)

        # ==========================
        # 编辑和删除
        # ==========================

        actions = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(42),
            spacing=dp(10)
        )

        actions.add_widget(
            self.button(
                "编辑课程",
                lambda row=r:
                self.load_record(row),
                42,
                "soft"
            )
        )

        delete_btn = self.button(
            "删除",
            lambda rid=r["id"]:
            self.delete_record(rid),
            42,
            "red"
        )

        delete_btn.size_hint_x = 1

        actions.add_widget(delete_btn)

        card.add_widget(actions)

        return card

    def delete_record(self, rid):
        box = BoxLayout(
            orientation="vertical",
            padding=dp(14),
            spacing=dp(12)
        )

        box.add_widget(Label(
            text="确定要删除这条课程记录吗？",
            font_name="ChineseFont",
            color=COLORS["text"]
        ))

        actions = BoxLayout(
            size_hint_y=None,
            height=dp(44),
            spacing=dp(8)
        )

        popup = Popup(
            title="确认删除",
            content=box,
            size_hint=(.86, None),
            height=dp(190)
        )

        cancel = Button(
            text="取消",
            font_name="ChineseFont",
            background_normal="",
            background_color=(.90, .93, .97, 1),
            color=COLORS["text"]
        )

        confirm = Button(
            text="删除",
            font_name="ChineseFont",
            background_normal="",
            background_color=COLORS["danger"],
            color=(1, 1, 1, 1)
        )

        cancel.bind(on_release=popup.dismiss)

        def do_delete(*_):
            self.db.soft_delete_record(rid)
            popup.dismiss()
            if self.sm.current == "calendar":
                self.refresh_calendar()
            else:
                self.refresh_records()

        confirm.bind(on_release=do_delete)

        actions.add_widget(cancel)
        actions.add_widget(confirm)
        box.add_widget(actions)

        popup.open()

    def load_record(self,r):
        self.go("add")
        self.editing_id = r.get("id")
        if hasattr(self, "preview"):
            self.preview.text = "当前为编辑模式：保存课程将更新这条记录。"
        self.f_date.input.text=r["日期"];self.f_start.input.text=r["开始时间"];self.f_end.input.text=r["结束时间"]
        self.f_location.input.text=r["地点"]
        self.f_count.input.text=str(r["学生人数"])
        self.f_names.text=r["学生姓名"]
        self.on_student_count_change(self.f_count.input, str(r["学生人数"]))
        self.f_subject.input.text=r["学科"];self.f_grade.input.text=r["年级"]
        self.f_normal.input.text=str(r["正常课时"]);self.f_triple.input.text=str(r["三倍课时"]);self.f_total.input.text=str(r["总课时"])
        self.f_teacher.input.text=r.get("任课老师","")

    def month_bar(self, navigate):
        bar = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(4))
        title = Label(font_name="ChineseFont", font_size="15sp", bold=True,
                      color=COLORS["text"])
        for caption, delta in (("上月", -1), ("下月", 1), ("今", 0)):
            btn = self.button(caption, lambda step=delta: navigate(step), 46, "soft")
            btn.padding = (0, 0)
            btn.size_hint_x = None
            btn.width = dp(52 if delta else 44)
            bar.add_widget(btn)
            if delta == -1:
                bar.add_widget(title)
        return bar, title

    def calendar_content(self):
        self.calendar_day = date.today()
        self.week_target = DateField("目标周日期（自动定位到周一）",
                                     self.calendar_day.isoformat(), self.open_date_picker)
        self.calendar_view = CalendarView(self, course_hours, shift_month)
        return self.calendar_view

    def load_calendar_month(self):
        """按月读取当前月份，完整页面刷新时另行加载补齐日期。"""
        self.calendar_view.render(current_only=True)

    def refresh_calendar(self):
        self.calendar_view.refresh()

    def form_state(self):
        return tuple(getattr(self, "f_" + field).text for field in (
            "date", "start", "end", "location", "count", "names", "subject",
            "grade", "normal", "triple", "total", "teacher", "template"
        ))

    def calendar_create(self, day, start=None, template=None, edit=None):
        if getattr(self, "editing_id", None) or self.form_state() != self.empty_form:
            self.notice("录入页有未保存内容", "请先进入录入页保存或清空草稿，再从日历操作。")
            return
        if edit:
            self.load_record(edit)
            return
        self.f_date.input.text = day.isoformat()
        if start is not None:
            end = min(start + 60, 1439)
            self.f_start.input.text = f"{start//60:02}:{start%60:02}"
            self.f_end.input.text = f"{end//60:02}:{end%60:02}"
        self.go("add")
        if template:
            self.refresh_course_template_options()
            label = next((k for k, t in self._course_template_map.items() if t == template), None)
            if label:
                self.f_template.input.text = label

    def copy_previous_week(self):
        try:
            target=parse_date(self.week_target.text); target-=timedelta(days=target.weekday())
            count=self.db.copy_week(target)
            self.notice("复制完成",f"已复制上一周课程：{count} 条。\n请检查日期及重复课程。")
            self.refresh_calendar()
        except Exception as e:self.notice("复制失败",str(e))

    def templates_content(self):
        c = self.column(dp(10))
        c.padding = [dp(8), dp(10), dp(8), dp(14)]
        form = Surface(
            orientation="vertical", padding=dp(12), spacing=dp(7),
            size_hint_y=None, height=dp(840), bg=COLORS["surface"], radius=16
        )
        form.add_widget(self.section_title("模板信息"))
        self.t_student = Field("学生姓名（多人用顿号分隔）")
        self.t_count = Field("学生人数", "1")
        self.t_grade = SelectField("年级", GRADES, "8年级")
        self.t_location = SelectField("上课地点", LOCATIONS, LOCATIONS[0])
        self.t_teachers = Field("任课老师（多个用顿号分隔）")
        self.t_weekday = SelectField("每周星期", WEEKDAYS, "周一")
        self.t_start = TimeField("开始时间", "16:00", self.open_time_picker)
        self.t_end = TimeField("结束时间", "17:00", self.open_time_picker)
        self.t_subject = SelectField("学科", SUBJECTS, "数学")
        self.template_fields = [self.t_student, self.t_count, self.t_grade, self.t_location,
                                self.t_teachers, self.t_weekday, self.t_start, self.t_end, self.t_subject]
        for field in self.template_fields:
            form.add_widget(field)
        form.add_widget(self.button("保存 / 更新模板", self.save_template, 44, "blue"))
        form.add_widget(self.button("清空表单", self.clear_template_form, 40, "gray"))
        c.add_widget(form)
        c.add_widget(self.section_title("已保存模板"))
        self.template_box = self.column(dp(7))
        c.add_widget(self.template_box)
        return c

    def load_templates(self):
        try:
            with open(self.templates_path,"r",encoding="utf-8") as f:data=json.load(f)
            if not isinstance(data,dict):raise ValueError()
            data.setdefault("weekly_templates",[]);data.setdefault("teachers",{})
            return data
        except Exception:return {"weekly_templates":[],"teachers":{}}
    def persist_templates(self):
        """原子写入课程模板，避免写入中断造成 JSON 文件损坏。"""
        path = Path(self.templates_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_name(path.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(self.templates, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(temp_path), str(path))
        except Exception:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                pass
            raise
    def refresh_course_template_options(self):
        if not hasattr(self, "f_template"):
            return
        self._course_template_map = {}
        labels = ["不使用模板"]
        for template in self.templates.get("weekly_templates", []):
            base = f"{template.get('student', '未命名学生')} · {template.get('subject', '未设置学科')} · {template.get('weekday', '')} {template.get('start', '')}".strip()
            label = base
            suffix = 2
            while label in self._course_template_map:
                label = f"{base} ({suffix})"
                suffix += 1
            self._course_template_map[label] = template
            labels.append(label)
        self.f_template.input.values = labels
        if self.f_template.text not in labels:
            self.f_template.input.text = labels[0]

    def refresh_templates(self):
        if not hasattr(self,"template_box"):return
        self.template_box.clear_widgets()
        for t in self.templates.get("weekly_templates",[]):
            self.template_box.add_widget(self.button(f"{t['student']} | {t['grade']} | {t['weekday']} {t['start']}-{t['end']} | {t['subject']} | {'、'.join(t.get('teachers',[]))}",lambda x=t:self.select_template(x),56))
            self.template_box.add_widget(self.button("删除此模板",lambda x=t:self.delete_template(x["id"]),36))
        if not self.template_box.children:self.template_box.add_widget(self.label("暂无模板",36))
        self.refresh_course_template_options()

    def save_template(self):
        if not self.t_student.text:self.notice("提示","请填写学生姓名");return
        try:
            student_count=max(1,int(self.t_count.text or "1"))
        except ValueError:
            self.notice("提示","学生人数必须是正整数");return
        teachers=[x.strip() for x in self.t_teachers.text.replace("，","、").replace(",","、").split("、") if x.strip()]
        t={"id":str(uuid.uuid4()),"student":self.t_student.text,"student_count":student_count,"grade":self.t_grade.text,"location":self.t_location.text,"teachers":teachers,"weekday":self.t_weekday.text,"start":self.t_start.text,"end":self.t_end.text,"subject":self.t_subject.text}
        existing=next((x for x in self.templates["weekly_templates"] if x["student"]==t["student"] and x["subject"]==t["subject"] and x["weekday"]==t["weekday"]),None)
        if existing: t["id"]=existing["id"];self.templates["weekly_templates"].remove(existing)
        self.templates["weekly_templates"].append(t);self.persist_templates();self.refresh_templates();self.notice("模板已保存","已保存或更新该学生的课程模板。录入课程时可直接选择。")

    def select_template(self,t):
        self.t_student.input.text=t["student"]
        self.t_count.input.text=str(t.get("student_count", 1))
        self.t_grade.input.text=t["grade"]
        self.t_location.input.text=t.get("location", LOCATIONS[0])
        self.t_teachers.input.text="、".join(t.get("teachers",[])) if isinstance(t.get("teachers",[]), list) else str(t.get("teachers", ""))
        self.t_weekday.input.text=t["weekday"]
        self.t_start.input.text=t["start"]
        self.t_end.input.text=t["end"]
        self.t_subject.input.text=t["subject"]

    def delete_template(self,tid):
        self.templates["weekly_templates"]=[x for x in self.templates["weekly_templates"] if x["id"]!=tid];self.persist_templates();self.refresh_templates()

    def clear_template_form(self):
        self.t_student.input.text=""
        self.t_count.input.text="1"
        self.t_grade.input.text="8年级"
        self.t_location.input.text=LOCATIONS[0]
        self.t_teachers.input.text=""
        self.t_start.input.text="16:00"
        self.t_end.input.text="17:00"
        self.t_subject.input.text="数学"

    def detail_card(self, background=None):
        card = Surface(orientation="vertical", size_hint_y=None,
                       padding=dp(10), spacing=dp(3), bg=background or COLORS["surface"])
        card.bind(minimum_height=card.setter("height"))
        return card

    def salary_content(self):
        c = self.column(dp(10))
        self.salary_month = date.today().replace(day=1)
        bar, self.salary_title = self.month_bar(self.navigate_salary)
        c.add_widget(bar)
        self.salary_summary = self.column()
        c.add_widget(self.salary_summary)
        c.add_widget(self.button("计算工资并导出明细", self.calculate_salary))
        # 保留直接跳转指定年月的入口，跨年时无需逐月翻页。
        jump = BoxLayout(size_hint_y=None, height=dp(68), spacing=dp(8))
        self.sal_year = Field("年份", str(self.salary_month.year))
        self.sal_month = Field("月份", str(self.salary_month.month))
        jump.add_widget(self.sal_year)
        jump.add_widget(self.sal_month)
        jump.add_widget(self.button("查看", self.refresh_salary, 44, "soft"))
        c.add_widget(jump)
        self.salary_details = self.column()
        c.add_widget(self.salary_details)
        return c

    def navigate_salary(self, delta):
        month = shift_month(self.salary_month, delta) if delta else date.today()
        self.sal_year.input.text = str(month.year)
        self.sal_month.input.text = str(month.month)
        self.refresh_salary()

    def refresh_salary(self):
        self.salary_summary.clear_widgets()
        self.salary_details.clear_widgets()
        try:
            month = date(int(self.sal_year.text), int(self.sal_month.text), 1)
            self.salary_month = month
            self.salary_title.text = month.strftime("%Y年%m月")
            # 全部历史用于自然周跨月去重，浏览月份时不触发导出。
            result = salary_for_month(self.db.get_records(), month.year, month.month)
            if not result["rows"]:
                self.salary_summary.add_widget(self.label("该月没有课程记录，可切换月份查看。"))
                return
            self.render_salary(result)
            return result
        except Exception as exc:
            self.salary_summary.add_widget(self.label(f"无法统计，请核对年月和课程数据。{exc}"))

    def render_salary(self, result):
        rows = result["rows"]
        hero = HeroBanner(orientation="vertical", size_hint_y=None, padding=dp(15),
                          spacing=dp(4), bg=COLORS["primary_dark"])
        hero.bind(minimum_height=hero.setter("height"))
        white = COLORS["surface"]
        hero.add_widget(self.label("当月总收入  /  元", color=white, font_size="13sp"))
        amount = self.label(f"{result['total_salary']:,.2f}", color=white, font_size="32sp")
        amount.bold = True
        hero.add_widget(amount)
        hours = sum(row["总课时"] for row in rows)
        days = len({row["日期"] for row in rows})
        hero.add_widget(self.label(f"{hours:g} 总课时    ·    {days} 天授课    ·    {len(rows)} 节",
                                   color=white, font_size="13sp"))
        self.salary_summary.add_widget(hero)

        card = self.detail_card()
        bar = SalaryBreakdownBar()
        bar.set_values(result["fixed_salary"], result["lesson_salary"], result["info_fee"])
        card.add_widget(bar)
        grid = GridLayout(cols=2, spacing=dp(4), size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))
        for caption, key, color in (
            ("固定工资", "fixed_salary", COLORS["primary"]),
            ("课时费（含加班）", "lesson_salary", (0.05, 0.45, 0.34, 1)),
            ("信息费合计", "info_fee", (0.69, 0.39, 0.04, 1)),
            (f"其中加班增额 · {len(result['overtime_rows'])}节", "overtime_salary", COLORS["primary_dark"]),
        ):
            tile = self.detail_card(COLORS["background"])
            tile.add_widget(self.label(caption, color=color, font_size="12sp"))
            tile.add_widget(self.label(f"¥ {result[key]:,.2f}", font_size="17sp"))
            grid.add_widget(tile)
        card.add_widget(grid)
        card.add_widget(self.label("三倍课时计为加班，增额已包含在课时费中。", font_size="12sp"))
        self.salary_summary.add_widget(card)

        details = self.salary_details
        details.add_widget(self.section_title("固定工资与校区汇总"))
        fixed = self.detail_card()
        for key in ("基本工资", "晚托", "全勤", "教师资格证补贴"):
            fixed.add_widget(self.label(f"{key}    ¥ {result['summary'][key]:,.2f}", font_size="13sp"))
        details.add_widget(fixed)
        for name, values in result["location_totals"].items():
            item = self.detail_card()
            item.add_widget(self.label(f"{name}    ¥ {values['校区合计']:,.2f}",
                                       color=COLORS["primary_dark"]))
            item.add_widget(self.label(
                f"{values['总课时']:g} 课时    课时费 {values['课时费']:.2f}    "
                f"信息费 {values['学生信息费']:.2f}", font_size="13sp"))
            details.add_widget(item)

        details.add_widget(self.section_title("每周收入明细"))
        # 两个列表由同一计算函数按相同时间顺序生成，避免同名同时间记录互相覆盖。
        overtime = iter(result["overtime_rows"])
        previous = None
        for row in rows:
            day = parse_date(row["日期"])
            monday = day - timedelta(days=day.weekday())
            if previous != monday:
                previous = monday
                week = self.detail_card(COLORS["primary_light"])
                sunday = monday + timedelta(days=6)
                week.add_widget(self.label(f"{monday:%m/%d} — {sunday:%m/%d}",
                                           color=COLORS["primary_dark"]))
                fee = result["info_fee_weeks"].get(monday)
                if fee:
                    self.salary_badge(week, f"含信息费   ¥ {fee['fee']:.2f}", (0.67, 0.35, 0.02, 1))
                    week.add_widget(self.label("、".join(fee["students"]), font_size="13sp"))
                details.add_widget(week)
            item = self.detail_card()
            line = GridLayout(cols=2, size_hint_y=None)
            line.bind(minimum_height=line.setter("height"))
            line.add_widget(self.label(f"{day:%m/%d}  {row['开始时间']}–{row['结束时间']}",
                                       font_size="13sp"))
            wage = self.label(f"¥ {row['课时工资']:,.2f}", color=COLORS["primary_dark"], font_size="16sp")
            wage.halign = "right"
            line.add_widget(wage)
            item.add_widget(line)
            item.add_widget(self.label(
                f"{row.get('学生姓名') or '未填写'}   {row.get('学科', '')}   {row['总课时']:g} 课时"))
            if row["三倍课时"] > 0:
                extra = next(overtime)
                tag = "节假日加班" if day in self.holidays else "周末加班" if day.weekday() >= 5 else "加班"
                self.salary_badge(item, f"{tag}   已含增额 ¥ {extra['加班增加工资']:.2f}", COLORS["danger"])
                item.add_widget(self.label(
                    f"实际 {extra['实际加班课时']:g}   折算 {extra['三倍折算课时']:g}   "
                    f"增加 {extra['额外增加课时']:g} 课时", font_size="12sp"))
            if hours_adjusted(row):
                self.salary_badge(item, "课时与自动值不同", COLORS["primary_dark"])
            details.add_widget(item)

    def salary_badge(self, card, text, color):
        badge = Surface(bg=(*color[:3], 0.10), radius=10, padding=dp(3), size_hint_y=None)
        badge.bind(minimum_height=badge.setter("height"))
        badge.add_widget(self.label(text, color=color, font_size="12sp"))
        card.add_widget(badge)

    def calculate_salary(self):
        result = self.refresh_salary()
        if not result:
            return
        try:
            year, month = self.salary_month.year, self.salary_month.month
            from exporter import export_salary, excel_filename

            filename = excel_filename(self.salary_month, monthly=True)
            path = os.path.join(app_data_dir(), filename)

            path = export_salary(path, result)

            overtime_text = "\n".join(
                f"{r['学生姓名']} {r['日期']}："
                f"加班{r['实际加班课时']:g}课时，"
                f"折算{r['三倍折算课时']:g}课时，"
                f"额外增加{r['额外增加课时']:g}课时，"
                f"增加{r['加班增加工资']:.2f}元"
                for r in result.get("overtime_rows", [])
            ) or "本月无加班记录"

            if platform == "android":
                self._save_export_file(
                    path,
                    filename,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "工资 Excel 导出成功"
                )

                self.notice(
                    "工资统计完成",
                    f"本月工资：{result['total_salary']:.2f}元\n"
                    f"加班工资差额（已包含在课时费中）："
                    f"{result['overtime_salary']:.2f}元\n"
                    f"{overtime_text}\n\n"
                    "请在接下来的系统窗口中选择 Excel 保存位置。"
                )

            else:
                self.notice(
                    "统计完成",
                    f"本月工资：{result['total_salary']:.2f}元\n"
                    f"加班工资差额（已包含在课时费中）："
                    f"{result['overtime_salary']:.2f}元\n"
                    f"{overtime_text}\n\n"
                    f"Excel 已保存：{path}"
                )

        except Exception as exc:
            self.notice("计算失败", str(exc))


    def _cloud_paths(self):
        """百度网盘凭证仅保存在应用私有目录。"""
        cloud_dir = Path(app_data_dir()) / "cloud"
        cloud_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(cloud_dir, 0o700)
        return {
            "directory": cloud_dir,
            "config": cloud_dir / "config.json",
            "token": cloud_dir / "token.json",
            "state": cloud_dir / "state.json",
        }

    def open_cloud_config(self):
        """打开百度网盘配置与授权入口。"""
        paths = self._cloud_paths()
        from cloud_backup import CloudBackupClient
        try:
            config = CloudBackupClient.load_config(paths["config"])
        except Exception as exc:
            self.notice("配置读取失败", str(exc))
            return
        root = self.column(dp(10))
        root.padding = dp(10)
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        scroll.add_widget(root)
        popup = Popup(title="百度网盘配置与授权", title_font="ChineseFont", title_size="17sp",
                      title_color=COLORS["text"], content=scroll, size_hint=(.94, .86),
                      background="", background_color=(1,1,1,1))
        self._cloud_key_field = Field("百度网盘 AppKey", config["client_id"])
        self._cloud_folder = Field("已授权的网盘应用目录", config["app_folder"])
        self._cloud_secret_field = Field("SecretKey · 仅本机保存", "", "同一应用留空沿用原值")
        self._cloud_secret_field.input.password = True
        for field in (self._cloud_key_field, self._cloud_folder, self._cloud_secret_field):
            root.add_widget(field)
            field.input.bind(focus=lambda w, active: Clock.schedule_once(
                lambda dt: scroll.scroll_to(w, padding=dp(12)), .25) if active else None)
        root.add_widget(self.label("可直接发起授权。完成授权需对应的 SecretKey。更换应用后可能需重新授权。",
                                   font_size="12sp", color=COLORS["text_secondary"]))

        def reset():
            try:
                defaults = CloudBackupClient.reset_config(paths["config"])
            except Exception as exc:
                self.notice("恢复失败", str(exc))
                return
            self._cloud_key_field.input.text = defaults["client_id"]
            self._cloud_folder.input.text = defaults["app_folder"]
            self._cloud_secret_field.input.text = ""
            self.notice("已恢复默认配置", "已有授权凭证文件未更改。")

        def save():
            try:
                self._save_cloud_config()
                popup.dismiss()
            except Exception as exc:
                self.notice("保存失败", str(exc))

        root.add_widget(self.button("保存并开始授权", lambda: self._save_and_start_cloud_authorization(popup)))
        root.add_widget(self.button("仅保存配置", save, 44, "soft"))
        root.add_widget(self.button("恢复默认配置", reset, 44, "soft"))
        root.add_widget(self.button("关闭", popup.dismiss, 44, "gray"))
        popup.open()
        return popup

    def _save_cloud_config(self):
        from cloud_backup import CloudBackupClient
        return CloudBackupClient.save_config(self._cloud_paths()["config"], self._cloud_key_field.text,
                                             self._cloud_secret_field.text, self._cloud_folder.text)

    def _save_and_start_cloud_authorization(self, popup):
        from cloud_backup import CloudBackupClient
        paths = self._cloud_paths()
        try:
            self._save_cloud_config()
            client = CloudBackupClient(
                paths["config"],
                paths["token"]
            )
            authorize_url = client.build_authorize_url(paths["state"])

            if platform == "android":
                from jnius import autoclass
                Intent = autoclass("android.content.Intent")
                Uri = autoclass("android.net.Uri")
                PythonActivity = autoclass(
                    "org.kivy.android.PythonActivity"
                )
                intent = Intent(
                    Intent.ACTION_VIEW,
                    Uri.parse(authorize_url)
                )
                PythonActivity.mActivity.startActivity(intent)
            else:
                opened = webbrowser.open(authorize_url)
                if not opened:
                    raise RuntimeError("无法打开浏览器，请检查系统浏览器设置。")

            popup.dismiss()
            self._open_cloud_code_dialog()

        except Exception as exc:
            self.notice("百度网盘授权失败", str(exc))

    def _open_cloud_code_dialog(self):
        """接收用户从百度授权回调页面复制的 code 和 state。"""
        from cloud_backup import CloudBackupClient
        root = self.column(dp(10))
        root.padding = dp(10)
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(root)
        needs_secret = not CloudBackupClient.load_config(self._cloud_paths()["config"]).get("client_secret")
        if needs_secret:
            secret = Field("百度网盘 SecretKey", "", "完成授权时必填")
            secret.input.password = True
            root.add_widget(secret)

        code_field = Field(
            "授权 code",
            "",
            "粘贴授权成功页面 URL 中的 code 参数"
        )
        state_field = Field(
            "授权 state",
            "",
            "粘贴同一 URL 中的 state 参数"
        )
        root.add_widget(code_field)
        root.add_widget(state_field)

        tip = Label(
            text="请从授权成功页面的地址栏复制 code 和 state。不要把它们发送给他人。",
            font_name="ChineseFont",
            font_size="11sp",
            color=COLORS["text_secondary"],
            size_hint_y=None,
            height=dp(44),
            halign="left",
            valign="middle"
        )
        tip.bind(size=lambda w, *_: setattr(w, "text_size", w.size))
        root.add_widget(tip)

        actions = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(10)
        )
        popup = Popup(
            title="完成百度网盘授权",
            title_font="ChineseFont",
            title_size="17sp",
            content=scroll, title_color=COLORS["text"],
            size_hint=(.94, .82),
            auto_dismiss=False,
            background="",
            background_color=(1, 1, 1, 1),
            separator_color=(0.78, 0.84, 0.92, 1)
        )

        cancel = Button(
            text="稍后填写",
            font_name="ChineseFont",
            background_normal="",
            background_down="",
            background_color=(0.90, 0.93, 0.97, 1),
            color=COLORS["text"]
        )
        submit = Button(
            text="验证并保存授权",
            font_name="ChineseFont",
            background_normal="",
            background_down="",
            background_color=COLORS["primary"],
            color=(1, 1, 1, 1)
        )
        cancel.bind(on_release=lambda *_: popup.dismiss())
        def finish(*_):
            if needs_secret:
                if not secret.text:
                    self.notice("请填写 SecretKey", "请输入此应用对应的 SecretKey。")
                    return
                try:
                    path = self._cloud_paths()["config"]
                    config = CloudBackupClient.load_config(path)
                    CloudBackupClient.save_config(path, config["client_id"], secret.text)
                except Exception as exc:
                    self.notice("配置保存失败", str(exc))
                    return
            self._submit_cloud_authorization(popup, code_field.text, state_field.text)
        submit.bind(on_release=finish)
        actions.add_widget(cancel)
        actions.add_widget(submit)
        root.add_widget(actions)
        popup.open()

    def _submit_cloud_authorization(self, popup, code, state):
        """在后台交换授权码，避免网络操作阻塞 Kivy UI。"""
        if not code or not state:
            self.notice("授权信息不完整", "请填写 code 和 state。")
            return

        from cloud_backup import CloudBackupClient

        paths = self._cloud_paths()
        popup.dismiss()

        def worker():
            try:
                client = CloudBackupClient(
                    paths["config"],
                    paths["token"]
                )
                result = client.exchange_code(
                    code,
                    state,
                    paths["state"]
                )
                message = (
                    "百度网盘授权成功。\n"
                    f"授权目录数量：{result['authorized_path_count']}\n"
                    f"Token 有效期：{result['expires_in']} 秒"
                )
                Clock.schedule_once(
                    lambda _dt: self.notice("百度网盘授权成功", message),
                    0
                )
            except Exception as exc:
                error_message = str(exc)
                Clock.schedule_once(
                    lambda _dt: self.notice("百度网盘授权失败", error_message),
                    0
                )

        threading.Thread(
            target=worker,
            name="cloud-oauth",
            daemon=True
        ).start()

    def export_content(self):
        c = self.column(dp(10))
        c.padding = [dp(8), dp(10), dp(8), dp(14)]

        data_card = Surface(
            orientation="vertical", padding=dp(12), spacing=dp(8),
            size_hint_y=None, height=dp(380), bg=COLORS["surface"], radius=16
        )
        data_card.add_widget(self.section_title("数据导入与备份"))
        data_card.add_widget(self.label(
            "导出 Excel / JSON 时可选择手机保存位置；恢复 JSON 时可从手机文件中选择备份。",
            48, COLORS["text_secondary"], "12sp"
        ))
        data_card.add_widget(self.button("导出全部课程记录 Excel", self.export_records, 44, "blue"))
        data_card.add_widget(self.button("从 Excel 导入课程记录", self.choose_excel_import, 44, "green"))
        data_card.add_widget(self.label(
            "Excel 导入采用追加方式，不覆盖已有课程；完全相同的记录会自动跳过。",
            40, COLORS["text_secondary"], "11sp"
        ))
        data_card.add_widget(self.button("导出 JSON 备份文件", self.backup_json, 44, "soft"))
        data_card.add_widget(self.button("从 JSON 备份恢复", self.restore_json, 44, "gray"))
        data_card.add_widget(self.button("配置 / 授权百度网盘", self.open_cloud_config, 44, "blue"))
        data_card.add_widget(self.label(
            "云备份包含课程和个人日程（含已删除数据）。首次使用请授权。",
            36, COLORS["text_secondary"], "11sp"
        ))
        data_card.add_widget(self.button(
            "备份到百度网盘",
            self.upload_cloud_backup,
            44,
            "green"
        ))
        data_card.add_widget(self.button(
            "从百度网盘恢复",
            self.restore_cloud_backup,
            44,
            "blue"
        ))
        data_card.bind(minimum_height=data_card.setter("height"))
        data_card.height = data_card.minimum_height
        c.add_widget(data_card)

        update_card = Surface(
            orientation="vertical", padding=dp(12), spacing=dp(7),
            size_hint_y=None, height=dp(170), bg=COLORS["surface"], radius=16
        )
        update_card.add_widget(self.section_title("软件更新"))
        update_card.add_widget(self.label(
            f"当前版本：{APP_VERSION}。更新来自项目 GitHub Releases；安装新版时不要卸载旧版。",
            42, COLORS["text_secondary"], "11sp"
        ))
        update_card.add_widget(self.button("检查软件更新", self.check_for_updates, 42, "green"))
        c.add_widget(update_card)

        holiday_card = Surface(
            orientation="vertical", padding=dp(12), spacing=dp(7),
            size_hint_y=None, height=dp(242), bg=COLORS["surface"], radius=16
        )
        holiday_card.add_widget(self.section_title("节假日设置"))
        holiday_text = "、".join(x.isoformat() for x in sorted(self.holidays))
        self.holiday_field = Field("已选择的节假日", holiday_text, "请点击下方日历按钮选择日期")
        self.holiday_field.input.readonly = True
        holiday_card.add_widget(self.holiday_field)
        holiday_card.add_widget(self.button("打开日历选择节假日（可多选）", self.open_holiday_calendar, 42, "soft"))
        holiday_card.add_widget(self.button("保存节假日设置", self.save_holiday_config, 42, "blue"))
        c.add_widget(holiday_card)
        self.export_status = self.label("", 60)
        c.add_widget(self.export_status)
        return c

    def check_for_updates(self, silent=False):
        """后台检查 GitHub Releases；只提示并打开发布页，不自动安装。"""
        if getattr(self, "_update_check_running", False):
            if not silent:
                self.notice("正在检查", "正在连接 GitHub 检查更新，请稍候。")
            return
        self._update_check_running = True

        def worker():
            try:
                release = check_github_release(timeout=8)
                error = None
            except Exception as exc:
                release = None
                error = str(exc)

            def show_result(_dt):
                self._update_check_running = False
                if error:
                    if not silent:
                        self.notice("检查更新失败", error + "\n\n你仍然可以正常离线使用软件。")
                    return

                latest = release["version"]
                if not is_newer_version(latest, APP_VERSION):
                    if not silent:
                        self.notice("检查完成", f"当前版本：{APP_VERSION}\n已是最新版本。")
                    return

                notes = release.get("notes") or "暂无更新说明"
                content = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(10))
                content.add_widget(AutoLabel(
                    text=(f"发现新版本：{latest}\n当前版本：{APP_VERSION}\n\n"
                          f"更新说明：\n{notes}\n\n"
                          "请在 GitHub 发布页面下载与你的设备对应的安装包。\n"
                          "安装前请先保留本机数据；Android 更新时不要卸载旧版。"),
                    font_name="ChineseFont", font_size="14sp", color=COLORS["text"],
                    halign="left", valign="top", size_hint_y=1
                ))
                buttons = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
                later = Button(text="稍后", font_name="ChineseFont")
                open_page = Button(
                    text="打开下载页面", font_name="ChineseFont",
                    background_normal="", background_color=COLORS["success"],
                    color=(1, 1, 1, 1)
                )
                buttons.add_widget(later)
                buttons.add_widget(open_page)
                content.add_widget(buttons)
                popup = Popup(
                    title="发现软件更新", title_font="ChineseFont",
                    content=content, size_hint=(.9, None), height=dp(360),
                    auto_dismiss=False, separator_color=COLORS["primary"]
                )
                later.bind(on_release=lambda *_: popup.dismiss())
                open_page.bind(on_release=lambda *_: self._open_update_page(release["url"], popup))
                popup.open()

            Clock.schedule_once(show_result, 0)

        threading.Thread(target=worker, name="course-update-check", daemon=True).start()

    def _open_update_page(self, url, popup=None):
        """在系统浏览器打开 GitHub Release 页面。"""
        if popup is not None:
            popup.dismiss()
        try:
            if platform == "android":
                from jnius import autoclass
                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                Intent = autoclass("android.content.Intent")
                Uri = autoclass("android.net.Uri")
                intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
                PythonActivity.mActivity.startActivity(intent)
            else:
                webbrowser.open(url)
        except Exception as exc:
            self.notice("无法打开下载页面", f"请复制并在浏览器中打开：\n{url}\n\n错误：{exc}")

    def choose_excel_import(self):
        """Open Android document picker and import the selected .xlsx after preview."""
        if platform == "android":
            try:
                from jnius import autoclass
                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                Intent = autoclass("android.content.Intent")
                intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
                # Some Android document providers do not filter correctly for the
                # XLSX MIME type. Let the user choose a file, then validate it with
                # openpyxl and show a clear error if it is not a supported workbook.
                intent.setType("*/*")
                intent.addCategory(Intent.CATEGORY_OPENABLE)
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                print("[ExcelImport] Launching Android document picker")
                PythonActivity.mActivity.startActivityForResult(
                    intent, self._excel_picker_request_code
                )
            except Exception as exc:
                print(f"[ExcelImport] Cannot launch picker: {exc}")
                self.notice("无法打开文件选择器", str(exc))
            return

        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
                path = filedialog.askopenfilename(
                    title="选择课程记录 Excel 文件",
                    filetypes=[("Excel 工作簿", "*.xlsx")]
                )
            finally:
                root.destroy()
            if path:
                self._load_excel_path(path)
        except Exception as exc:
            self.notice("无法选择 Excel 文件", f"请确认桌面环境可用，然后重试。\n{exc}")

    def _on_android_activity_result(self, request_code, result_code, intent):
        """统一处理 Android 文件选择和保存结果。"""
        try:
            request_code = int(request_code)
        except Exception:
            return

        if request_code not in (
            self._excel_picker_request_code,
            self._json_picker_request_code,
            self._save_picker_request_code,
        ):
            return

        # 用户取消操作
        if int(result_code) != -1:
            print(f"[FilePicker] User cancelled: request={request_code}")
            self._pending_save_bytes = None
            return

        if intent is None:
            Clock.schedule_once(
                lambda _dt: self.notice("文件操作失败", "系统没有返回文件信息，请重试。"),
                0
            )
            return

        try:
            uri = intent.getData()
            if uri is None:
                raise ValueError("系统没有返回有效的文件 URI。")

            if request_code == self._save_picker_request_code:
                Clock.schedule_once(
                    lambda _dt, selected_uri=uri: self._write_android_uri(selected_uri),
                    0
                )

            elif request_code == self._excel_picker_request_code:
                Clock.schedule_once(
                    lambda _dt, selected_uri=uri: self._read_android_excel_uri(selected_uri),
                    0
                )

            elif request_code == self._json_picker_request_code:
                Clock.schedule_once(
                    lambda _dt, selected_uri=uri: self._read_android_json_uri(selected_uri),
                    0
                )

        except Exception as exc:
            print(f"[FilePicker] Activity result error: {exc}")
            Clock.schedule_once(
                lambda _dt, error=str(exc): self.notice("文件操作失败", error),
                0
            )

    def _open_android_save_picker(self, raw, filename, mime_type, success_title):
        """打开 Android 系统保存窗口，保存指定字节内容。"""
        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")

            self._pending_save_bytes = bytes(raw)
            self._pending_save_filename = filename
            self._pending_save_title = success_title

            intent = Intent(Intent.ACTION_CREATE_DOCUMENT)
            intent.addCategory(Intent.CATEGORY_OPENABLE)
            intent.setType(mime_type)
            intent.putExtra(Intent.EXTRA_TITLE, filename)

            print(f"[FilePicker] Opening save picker: {filename}")

            PythonActivity.mActivity.startActivityForResult(
                intent,
                self._save_picker_request_code
            )

        except Exception as exc:
            self._pending_save_bytes = None
            self.notice("无法打开保存窗口", str(exc))

    def _write_android_uri(self, uri):
        """将暂存的文件内容写入 Android 系统返回的 content URI。"""
        stream = None

        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            resolver = PythonActivity.mActivity.getContentResolver()

            raw = self._pending_save_bytes
            filename = self._pending_save_filename
            success_title = self._pending_save_title

            if raw is None:
                raise ValueError("没有找到等待保存的文件内容，请重新导出。")

            stream = resolver.openOutputStream(uri)

            if stream is None:
                raise IOError("Android 无法创建目标文件，请更换保存位置。")

            # 逐字节写入，避免不同 Android / Pyjnius 版本的 byte[] 转换差异。
            for value in raw:
                stream.write(int(value))

            stream.flush()

            self._pending_save_bytes = None
            self._pending_save_filename = ""
            self._pending_save_title = ""

            self.export_status.text = f"保存成功：{filename}"
            self.notice(
                success_title or "保存成功",
                f"文件已保存：{filename}"
            )

            print(f"[FilePicker] Saved {len(raw)} bytes: {filename}")

        except Exception as exc:
            print(f"[FilePicker] Write failed: {exc}")
            self.notice("文件保存失败", str(exc))

        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _read_android_excel_uri(self, uri):
        """通过 ContentResolver 读取 Excel 文件。"""
        stream = None

        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            resolver = PythonActivity.mActivity.getContentResolver()

            stream = resolver.openInputStream(uri)

            if stream is None:
                raise IOError("Android 无法打开该文件。")

            raw = bytearray()

            while True:
                value = stream.read()

                if value == -1:
                    break

                raw.append(value & 0xFF)

            if not raw:
                raise ValueError("所选 Excel 文件为空。")

            print(f"[ExcelImport] Read {len(raw)} bytes")

            self._load_excel_bytes(bytes(raw))

        except Exception as exc:
            print(f"[ExcelImport] Read failed: {exc}")
            self.notice(
                "Excel 文件读取失败",
                f"{exc}\n\n请确认选择的是有效的 .xlsx 文件。"
            )

        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _read_android_json_uri(self, uri):
        """读取用户选择的 JSON 备份，并交给统一恢复流程验证。"""
        stream = None

        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            resolver = PythonActivity.mActivity.getContentResolver()

            stream = resolver.openInputStream(uri)

            if stream is None:
                raise IOError("Android 无法打开该 JSON 文件。")

            raw = bytearray()

            while True:
                value = stream.read()

                if value == -1:
                    break

                raw.append(value & 0xFF)

            if not raw:
                raise ValueError("JSON 备份文件为空。")

            data = json.loads(bytes(raw).decode("utf-8-sig"))

            self._restore_json_data(data)

        except Exception as exc:
            print(f"[JSONRestore] Read failed: {exc}")
            self.notice("恢复失败", str(exc))

        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _save_export_file(self, path, filename, mime_type, success_title):
        """读取 exporter 生成的文件，再交给 Android 保存窗口。"""
        try:
            with open(path, "rb") as file:
                raw = file.read()

            if not raw:
                raise IOError("生成的文件为空。")

            self._open_android_save_picker(
                raw,
                filename,
                mime_type,
                success_title
            )

        finally:
            # Android 已经把文件内容读入内存，不再需要私有目录中的临时文件。
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError as exc:
                print(f"[FilePicker] Temporary file cleanup failed: {exc}")

    def _load_excel_path(self, path):
        try:
            from exporter import import_records
            rows = import_records(path)
            self._preview_excel_import(rows)
        except Exception as exc:
            # 保留完整异常，方便区分文件格式、工作表字段和依赖问题。
            import traceback
            print("[ExcelImport] Excel 导入检查失败：", repr(exc), flush=True)
            traceback.print_exc()
            self.notice(
                "Excel 导入检查失败",
                f"{type(exc).__name__}: {exc}\n\n请检查文件是否为有效的 .xlsx 课程记录表。"
            )

    def _load_excel_bytes(self, raw):
        try:
            from exporter import import_records
            rows = import_records(BytesIO(raw))
            self._preview_excel_import(rows)
        except Exception as exc:
            import traceback
            print("[ExcelImport] Excel 字节导入检查失败：", repr(exc), flush=True)
            traceback.print_exc()
            self.notice(
                "Excel 导入检查失败",
                f"{type(exc).__name__}: {exc}\n\n请检查文件是否为有效的 .xlsx 课程记录表。"
            )

    def _preview_excel_import(self, rows):
        """Show a high-contrast, scrollable preview before importing records."""
        self._pending_excel_rows = rows

        # Use explicit light surfaces and dark text: Android Popup theme colors
        # can otherwise make preview text look washed out on some devices.
        root = BoxLayout(
            orientation="vertical",
            padding=(dp(14), dp(12), dp(14), dp(12)),
            spacing=dp(10)
        )
        root_bg = (0.97, 0.985, 1.0, 1)
        with root.canvas.before:
            Color(*root_bg)
            root_rect = RoundedRectangle(pos=root.pos, size=root.size, radius=[dp(14)])
        def sync_root_bg(*_):
            root_rect.pos = root.pos
            root_rect.size = root.size
        root.bind(pos=sync_root_bg, size=sync_root_bg)

        summary = Label(
            text=f"已读取 {len(rows)} 条课程记录",
            font_name="ChineseFont",
            font_size="17sp",
            bold=True,
            color=(0.06, 0.22, 0.43, 1),
            size_hint_y=None,
            height=dp(34),
            halign="left",
            valign="middle"
        )
        summary.bind(size=lambda w, *_: setattr(w, "text_size", w.size))
        root.add_widget(summary)

        preview_lines = []
        for index, row in enumerate(rows[:8], 1):
            preview_lines.append(
                f"{index}. {row.get('日期', '')}  "
                f"{row.get('开始时间', '')}-{row.get('结束时间', '')}\n"
                f"   {row.get('学生姓名', '')}  |  {row.get('学科', '')}  |  {row.get('年级', '')}"
            )
        if len(rows) > 8:
            preview_lines.append(f"\n……其余 {len(rows) - 8} 条记录将在确认后一起导入")
        if not rows:
            preview_lines.append("没有读取到课程记录，请检查 Excel 工作表和内容。")

        scroll = ScrollView(do_scroll_x=False, bar_width=dp(5))
        preview_card = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            padding=(dp(12), dp(12)),
            spacing=dp(8)
        )
        preview_card.bind(minimum_height=preview_card.setter("height"))
        with preview_card.canvas.before:
            Color(1, 1, 1, 1)
            card_rect = RoundedRectangle(pos=preview_card.pos, size=preview_card.size, radius=[dp(10)])
        def sync_card_bg(*_):
            card_rect.pos = preview_card.pos
            card_rect.size = preview_card.size
        preview_card.bind(pos=sync_card_bg, size=sync_card_bg)

        detail = AutoLabel(
            text="\n\n".join(preview_lines),
            font_name="ChineseFont",
            font_size="14sp",
            color=(0.10, 0.14, 0.21, 1),
            halign="left",
            valign="top",
            size_hint_y=None,
            padding=(dp(2), dp(4))
        )
        detail.bind(width=lambda w, *_: setattr(w, "text_size", (w.width, None)))
        detail.bind(texture_size=lambda w, size: setattr(w, "height", size[1] + dp(8)))
        preview_card.add_widget(detail)
        scroll.add_widget(preview_card)
        root.add_widget(scroll)

        tip = Label(
            text="确认后将追加到现有课程记录，不会删除或覆盖已有数据；重复记录会自动跳过。",
            font_name="ChineseFont",
            font_size="12sp",
            color=(0.25, 0.32, 0.42, 1),
            size_hint_y=None,
            height=dp(42),
            halign="left",
            valign="middle"
        )
        tip.bind(size=lambda w, *_: setattr(w, "text_size", w.size))
        root.add_widget(tip)

        actions = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
        popup = Popup(
            title="导入课程记录",
            title_font="ChineseFont",
            title_size="17sp",
            title_color=(0.06, 0.18, 0.34, 1),
            content=root,
            size_hint=(.93, .78),
            auto_dismiss=False,
            background="",  # 不依赖 Kivy 默认 modal atlas，避免 Android/打包环境缺少纹理
            background_color=(1, 1, 1, 1),
            separator_color=(0.78, 0.84, 0.92, 1)
        )
        cancel = Button(
            text="取消", font_name="ChineseFont", font_size="14sp",
            background_normal="", background_down="",
            background_color=(0.90, 0.93, 0.97, 1),
            color=(0.12, 0.20, 0.32, 1)
        )
        confirm = Button(
            text="确认导入", font_name="ChineseFont", font_size="14sp",
            background_normal="", background_down="",
            background_color=(0.08, 0.43, 0.32, 1),
            color=(1, 1, 1, 1)
        )
        cancel.bind(on_release=lambda *_: popup.dismiss())
        confirm.disabled = not bool(rows)
        confirm.bind(on_release=lambda *_: self._confirm_excel_import(popup))
        actions.add_widget(cancel)
        actions.add_widget(confirm)
        root.add_widget(actions)
        popup.open()

    def _confirm_excel_import(self, popup):
        try:
            rows = getattr(self, "_pending_excel_rows", [])
            # Fill missing lesson-hour values using the same calculation rules as manual entry.
            prepared = []
            for source in rows:
                row = dict(source)
                calculated = calculate_one_record(row)
                for key in ("正常课时", "三倍课时", "总课时"):
                    if row.get(key) in (None, ""):
                        row[key] = calculated[key]
                prepared.append(row)
            inserted, skipped = self.db.add_records_bulk(prepared)
            self._pending_excel_rows = []
            popup.dismiss()
            self.notice("导入完成", f"新增 {inserted} 条课程记录。\n跳过重复记录 {skipped} 条。\n原有记录未被覆盖。")
            if self.sm.current == "records":
                self.refresh_records()
            elif self.sm.current == "calendar":
                self.refresh_calendar()
        except Exception as exc:
            self.notice("导入失败", str(exc))

    def export_records(self):
        try:
            from exporter import export_records, excel_filename

            filename = excel_filename(date.today())
            path = os.path.join(app_data_dir(), filename)

            path = export_records(
                path,
                self.db.get_records()
            )

            if platform == "android":
                self._save_export_file(
                    path,
                    filename,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "课程记录 Excel 导出成功"
                )

                self.notice(
                    "导出完成",
                    "请在接下来的系统窗口中选择 Excel 保存位置。"
                )

            else:
                self.export_status.text = f"导出成功：{path}"
                self.notice("导出成功", path)

        except Exception as exc:
            self.notice("导出失败", str(exc))
    def upload_cloud_backup(self):
        """将当前课程和配置备份上传到百度网盘。"""

        if getattr(self, "_cloud_upload_running", False):
            self.notice("正在上传", "云端备份正在上传，请稍候。")
            return

        paths = self._cloud_paths()

        if not paths["config"].exists():
            self.notice("尚未配置", "请先配置并授权百度网盘。")
            return

        if not paths["token"].exists():
            self.notice("尚未授权", "请先完成百度网盘账号授权。")
            return

        try:
            from cloud_backup import CloudBackupClient

            client = CloudBackupClient(
                paths["config"],
                paths["token"]
            )

            # 在主线程读取当前数据，保持备份内容一致。
            raw = self.backup_bytes()

            from cloud_backup import backup_filename
            filename = backup_filename()

        except Exception as exc:
            self.notice("准备云端备份失败", str(exc))
            return

        self._cloud_upload_running = True
        self.notice("正在备份", "正在将课程与个人日程上传到百度网盘，请稍候。")

        def worker():
            try:
                result = client.upload_bytes(raw, filename)
                error = None
            except Exception as exc:
                result = None
                error = str(exc)

            def finish(_dt):
                self._cloud_upload_running = False

                if error:
                    self.notice("云端备份失败", error)
                    return

                self.notice(
                    "云端备份成功",
                    f"文件：{result.get('name', filename)}\n"
                    f"大小：{result.get('size', len(raw))} 字节"
                )

            Clock.schedule_once(finish, 0)

        try:
            threading.Thread(
                target=worker,
                daemon=True
            ).start()
        except Exception as exc:
            self._cloud_upload_running = False
            self.notice("无法启动上传", str(exc))

    def restore_cloud_backup(self):
        """从百度网盘获取备份列表。"""

        if getattr(self, "_cloud_restore_running", False):
            self.notice("正在处理", "云端备份操作正在进行，请稍候。")
            return

        paths = self._cloud_paths()

        if not paths["config"].exists():
            self.notice("尚未配置", "请先配置并授权百度网盘。")
            return

        if not paths["token"].exists():
            self.notice("尚未授权", "请先完成百度网盘账号授权。")
            return

        try:
            from cloud_backup import CloudBackupClient

            client = CloudBackupClient(
                paths["config"],
                paths["token"]
            )
        except Exception as exc:
            self.notice("云端配置异常", str(exc))
            return

        self._cloud_restore_running = True
        self.notice("正在获取", "正在获取百度网盘备份列表，请稍候。")

        def worker():
            try:
                backups = client.list_backups()
                error = None
            except Exception as exc:
                backups = None
                error = str(exc)

            def finish(_dt):
                self._cloud_restore_running = False

                if error:
                    self.notice("获取备份列表失败", error)
                    return

                if not backups:
                    self.notice(
                        "没有云端备份",
                        "百度网盘应用目录中暂时没有课程管家备份文件。"
                    )
                    return

                self._show_cloud_backup_list(backups)

            Clock.schedule_once(finish, 0)

        try:
            threading.Thread(
                target=worker,
                daemon=True
            ).start()
        except Exception as exc:
            self._cloud_restore_running = False
            self.notice("无法启动", str(exc))

    def _show_cloud_backup_list(self, backups):
        """显示百度网盘中的课程备份列表。"""

        root = BoxLayout(
            orientation="vertical",
            spacing=dp(8),
            padding=dp(12)
        )

        tip = Label(
            text="请选择要恢复的备份文件：",
            font_name="ChineseFont",
            font_size="13sp",
            color=COLORS["text_secondary"],
            size_hint_y=None,
            height=dp(32),
            halign="left",
            valign="middle"
        )
        tip.bind(size=lambda w, *_: setattr(w, "text_size", w.size))
        root.add_widget(tip)

        scroll = ScrollView(
            do_scroll_x=False,
            bar_width=dp(5)
        )

        items_box = BoxLayout(
            orientation="vertical",
            spacing=dp(7),
            size_hint_y=None
        )
        items_box.bind(
            minimum_height=items_box.setter("height")
        )

        for item in backups:
            name = item.get("name", "未知备份")
            size = item.get("size", 0)

            try:
                size_text = f"{int(size) / 1024:.1f} KB"
            except (TypeError, ValueError):
                size_text = "大小未知"

            try:
                timestamp = int(item.get("mtime", 0))
                time_text = (
                    datetime.fromtimestamp(timestamp).strftime(
                        "%Y-%m-%d %H:%M"
                    )
                    if timestamp > 0 else "时间未知"
                )
            except (TypeError, ValueError, OSError, OverflowError):
                time_text = "时间未知"

            button = Button(
                text=f"{name}\n{time_text}  ·  {size_text}",
                font_name="ChineseFont",
                font_size="12sp",
                halign="left",
                valign="middle",
                size_hint_y=None,
                height=dp(66),
                background_normal="",
                background_down="",
                background_color=(0.92, 0.95, 0.98, 1),
                color=COLORS["text"]
            )
            button.bind(
                size=lambda w, *_: setattr(
                    w, "text_size", (w.width - dp(20), w.height)
                )
            )
            button.bind(
                on_release=lambda *_args, selected=item: (
                    popup.dismiss(),
                    self._confirm_cloud_restore(selected)
                )
            )
            items_box.add_widget(button)

        scroll.add_widget(items_box)
        root.add_widget(scroll)

        close_button = Button(
            text="关闭",
            font_name="ChineseFont",
            font_size="14sp",
            size_hint_y=None,
            height=dp(44),
            background_normal="",
            background_down="",
            background_color=(0.90, 0.93, 0.97, 1),
            color=COLORS["text"]
        )

        popup = Popup(
            title="百度网盘云端备份",
            title_font="ChineseFont",
            title_size="17sp",
            content=root,
            size_hint=(.94, .78),
            auto_dismiss=False,
            background="",
            background_color=(1, 1, 1, 1),
            separator_color=(0.78, 0.84, 0.92, 1)
        )

        close_button.bind(on_release=lambda *_: popup.dismiss())
        root.add_widget(close_button)
        popup.open()

    def _confirm_cloud_restore(self, item):
        """确认用户选择的云端备份。"""

        root = BoxLayout(
            orientation="vertical",
            spacing=dp(12),
            padding=dp(14)
        )

        name = item.get("name", "未知备份")

        message = Label(
            text=(
                f"确定从百度网盘恢复以下备份吗？\n\n"
                f"{name}\n\n"
                "下载后将预览课程、个人日程和配置的恢复范围。"
                "恢复前会自动创建本地数据库快照。"
            ),
            font_name="ChineseFont",
            font_size="13sp",
            color=COLORS["text"],
            halign="left",
            valign="middle"
        )
        message.bind(size=lambda w, *_: setattr(w, "text_size", w.size))
        root.add_widget(message)

        actions = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(10)
        )

        popup = Popup(
            title="确认恢复云端备份",
            title_font="ChineseFont",
            title_size="17sp",
            content=root,
            size_hint=(.92, .48),
            auto_dismiss=False,
            background="",
            background_color=(1, 1, 1, 1),
            separator_color=(0.78, 0.84, 0.92, 1)
        )

        cancel = Button(
            text="取消",
            font_name="ChineseFont",
            background_normal="",
            background_down="",
            background_color=(0.90, 0.93, 0.97, 1),
            color=COLORS["text"]
        )

        confirm = Button(
            text="下载并预览",
            font_name="ChineseFont",
            background_normal="",
            background_down="",
            background_color=COLORS["primary"],
            color=(1, 1, 1, 1)
        )

        cancel.bind(on_release=lambda *_: popup.dismiss())

        confirm.bind(
            on_release=lambda *_: (
                popup.dismiss(),
                self._download_cloud_backup(item)
            )
        )

        actions.add_widget(cancel)
        actions.add_widget(confirm)
        root.add_widget(actions)
        popup.open()

    def _download_cloud_backup(self, item):
        """后台下载云端备份，完成后调用原有恢复流程。"""

        if getattr(self, "_cloud_restore_running", False):
            self.notice("正在处理", "云端备份操作正在进行，请稍候。")
            return

        paths = self._cloud_paths()

        try:
            from cloud_backup import CloudBackupClient

            client = CloudBackupClient(
                paths["config"],
                paths["token"]
            )
            fs_id = item.get("fs_id")
            filename = item.get("name", "云端备份")
        except Exception as exc:
            self.notice("准备下载失败", str(exc))
            return

        self._cloud_restore_running = True
        self.notice(
            "正在下载",
            f"正在下载备份文件：{filename}"
        )

        def worker():
            try:
                raw = client.download_bytes(fs_id)
                data = json.loads(raw.decode("utf-8-sig"))
                error = None
            except Exception as exc:
                data = None
                error = str(exc)

            def finish(_dt):
                self._cloud_restore_running = False

                if error:
                    self.notice("云端备份下载失败", error)
                    return

                # 在 Kivy 主线程执行原有校验、快照和事务恢复流程。
                self._restore_json_data(data)

            Clock.schedule_once(finish, 0)

        try:
            threading.Thread(
                target=worker,
                daemon=True
            ).start()
        except Exception as exc:
            self._cloud_restore_running = False
            self.notice("无法启动下载", str(exc))

    def backup_bytes(self):
        from cloud_backup import serialize_backup_data
        return serialize_backup_data(
            **self.db.backup_tables(), templates=self.templates,
            holidays=[day.isoformat() for day in sorted(self.holidays)],
            created_at=datetime.now().isoformat(timespec="seconds"))

    def backup_json(self):
        from cloud_backup import backup_filename
        filename = backup_filename()
        try:
            raw = self.backup_bytes()
            if platform == "android":
                self._open_android_save_picker(
                    raw,
                    filename,
                    "application/json",
                    "JSON 备份成功"
                )

                self.notice(
                    "准备备份",
                    "请在接下来的系统窗口中选择 JSON 备份文件的保存位置。"
                )

            else:
                path = Path(app_data_dir()) / filename
                suffix = 1
                while path.exists():
                    path = Path(app_data_dir()) / f"{Path(filename).stem}_{suffix:02d}.json"
                    suffix += 1
                temp_path = path.with_name(path.name + ".tmp")

                try:
                    with open(temp_path, "wb") as f:
                        f.write(raw)
                        f.flush()
                        os.fsync(f.fileno())

                    os.replace(str(temp_path), str(path))

                except Exception:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise

                self.export_status.text = f"备份成功：{path}"
                self.notice("备份成功", str(path))

        except Exception as exc:
            self.notice("备份失败", str(exc))

    def restore_json(self):
        """选择 JSON 文件，验证后恢复课程、模板和节假日配置。"""

        if platform == "android":
            try:
                from jnius import autoclass

                PythonActivity = autoclass(
                    "org.kivy.android.PythonActivity"
                )
                Intent = autoclass("android.content.Intent")

                intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
                intent.setType("application/json")
                intent.addCategory(Intent.CATEGORY_OPENABLE)
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)

                PythonActivity.mActivity.startActivityForResult(
                    intent,
                    self._json_picker_request_code
                )

            except Exception as exc:
                self.notice("无法打开备份文件选择器", str(exc))

            return

        from cloud_backup import is_backup_name
        directory = Path(app_data_dir())
        files = sorted((p for p in directory.iterdir() if p.is_file() and is_backup_name(p.name)),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        box = self.column()
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(box)
        dialog = Popup(title="选择本地备份", title_font="ChineseFont", title_color=COLORS["text"],
                       content=scroll, size_hint=(.94,.75), background="", background_color=(1,1,1,1))

        def select(path):
            dialog.dismiss()
            self._read_desktop_backup(path)

        def browse():
            from tkinter import filedialog
            path = filedialog.askopenfilename(initialdir=str(directory), filetypes=[("JSON", "*.json")])
            if path:
                select(path)
        box.add_widget(self.button("选择其他 JSON 文件", browse))
        for path in files:
            option = self.button(path.name, lambda p=path: select(p), 48, "soft")
            option.font_size = "12sp"
            box.add_widget(option)
        dialog.open()

    def _read_desktop_backup(self, path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)

            self._restore_json_data(data)

        except Exception as exc:
            self.notice("恢复失败", str(exc))

    def _restore_json_data(self, data):
        try:
            preview = restore_preview(self.db, data)
        except Exception as exc:
            self.notice("备份校验失败", str(exc))
            return
        modal, box = self.calendar_view.sheet("恢复预览")
        box.add_widget(self.label(preview))
        box.add_widget(self.button("取消", modal.dismiss, 44, "soft"))

        def confirm():
            modal.dismiss()
            try:
                if restore_preview(self.db, data) != preview:
                    raise ValueError("当前数据已变化，请重新预览")
                snapshot = restore_backup(self.db, data, self.templates_path, self.holidays_path)
            except Exception as exc:
                self.notice("恢复失败", str(exc))
                return
            self.templates = self.load_templates()
            self.holidays = load_holidays(self.holidays_path)
            set_holidays(self.holidays)
            self.refresh_templates()
            self.refresh_course_template_options()
            if hasattr(self, "holiday_field"):
                self.holiday_field.input.text = "、".join(d.isoformat() for d in sorted(self.holidays))
            self.reminders.refresh()
            self.notice("恢复完成", f"恢复前数据库快照：{snapshot}")

        box.add_widget(self.button("确认覆盖并恢复", confirm, 48, "red"))

if __name__ == "__main__":
    CourseApp().run()

