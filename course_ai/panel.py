# -*- coding: utf-8 -*-

"""
课程管家 AI 智能助手
Android Kivy 聊天界面优化版

保留：
1. 原有 CourseManagerAgent
2. 本机离线查询
3. 在线 AI 对话
4. AI 模型配置
5. 多轮对话
6. 后台线程处理

优化：
1. 聊天气泡
2. 独立上下滚动
3. 消息复制
4. 快捷提问
5. 固定输入栏
6. 本机查询独立窗口
"""

import threading
from pathlib import Path
from urllib.parse import urlsplit
from .core import ModelSettings, DEFAULT_URL, MODELS, normalize_base

from datetime import date, datetime

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.utils import platform

from kivy.graphics import Color, RoundedRectangle, Line

from kivy.effects.scroll import ScrollEffect

from kivy.uix.boxlayout import BoxLayout
from kivy.uix.widget import Widget
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.popup import Popup
from kivy.uix.textinput import TextInput
from kivy.uix.spinner import Spinner, SpinnerOption
from kivy.uix.scrollview import ScrollView

from .core import (
    CourseManagerAgent,
    AssistantError,
    VIEWS,
)

from .data import NoCoursesError


# ==========================================================
# 主题颜色
# ==========================================================

BLUE = (.16, .43, .82, 1)
DARK_BLUE = (.10, .29, .58, 1)

TEXT = (.12, .17, .25, 1)
SECONDARY = (.40, .48, .59, 1)

BG = (.950, .965, .988, 1)

WHITE = (1, 1, 1, 1)

LIGHT_BLUE = (.90, .94, 1, 1)

GREEN = (.08, .56, .41, 1)

LIGHT_GREEN = (.89, .97, .94, 1)

RED = (.78, .25, .29, 1)

LIGHT_RED = (1, .93, .93, 1)


# ==========================================================
# 圆角容器
# ==========================================================

class Card(BoxLayout):

    def __init__(
        self,
        bg=WHITE,
        radius=16,
        **kwargs
    ):

        super().__init__(**kwargs)

        with self.canvas.before:

            self._color = Color(*bg)

            self._rect = RoundedRectangle(
                pos=self.pos,
                size=self.size,
                radius=[dp(radius)]
            )

            Color(.35, .49, .70, .22)
            self.edge = Line(width=dp(.6))
            self.radius = dp(radius)
        self.bind(
            pos=self._sync,
            size=self._sync
        )

    def _sync(self, *_):

        self._rect.pos = self.pos
        self._rect.size = self.size
        self.edge.rounded_rectangle = (*self.pos, *self.size, self.radius)


# ==========================================================
# 自动高度文本
# ==========================================================

class ChatLabel(Label):

    def __init__(self, **kwargs):

        kwargs.setdefault(
            "font_name",
            "ChineseFont"
        )

        kwargs.setdefault(
            "font_size",
            "15sp"
        )

        kwargs.setdefault(
            "color",
            TEXT
        )

        kwargs.setdefault(
            "halign",
            "left"
        )

        kwargs.setdefault(
            "valign",
            "top"
        )

        kwargs.setdefault(
            "size_hint_y",
            None
        )

        kwargs.setdefault(
            "line_height",
            1.15
        )

        super().__init__(**kwargs)

        self.bind(
            width=self._update_width,
            texture_size=self._update_height
        )

        self._update_width()

    def _update_width(self, *_):

        self.text_size = (
            max(dp(10), self.width),
            None
        )

    def _update_height(self, *_):

        self.height = (
            self.texture_size[1] + dp(3)
        )


# ==========================================================
# 中文下拉选项
# ==========================================================

class ChineseSpinnerOption(SpinnerOption):

    def __init__(self, **kwargs):

        super().__init__(**kwargs)

        self.font_name = "ChineseFont"
        self.font_size = "14sp"

        self.height = dp(46)

        self.background_normal = ""
        self.background_down = ""

        self.background_color = LIGHT_BLUE
        self.color = DARK_BLUE


# ==========================================================
# 通用输入框
# ==========================================================

def field(hint="", value="", password=False):

    widget = TextInput(
        text=value,
        hint_text=hint,

        password=password,

        font_name="ChineseFont",
        font_size="14sp",

        multiline=False,

        size_hint_y=None,
        height=dp(46),

        padding=[
            dp(12),
            dp(10),
            dp(10),
            dp(8)
        ],

        background_normal="",
        background_active="",

        background_color=BG,

        foreground_color=TEXT,
        hint_text_color=SECONDARY,

        cursor_color=BLUE
    )


    def reveal(w, focused):
        if focused:
            def show(_):
                parent = w.parent
                while parent and not isinstance(parent, ScrollView):
                    parent = parent.parent
                if parent:
                    parent.scroll_to(w, padding=dp(12))
            Clock.schedule_once(show, .25)
    widget.bind(focus=reveal)
    return widget


def row(height=44):

    return BoxLayout(
        orientation="horizontal",
        size_hint_y=None,
        height=dp(height),
        spacing=dp(7)
    )


def make_popup(
    title,
    content,
    size=(.98, .97)
):

    return Popup(
        title=title,

        title_font="ChineseFont",

        title_size="17sp",

        title_color=TEXT,

        title_align="center",

        content=content,

        size_hint=size,

        background="",

        background_color=BG,

        separator_color=(
            .83, .88, .95, 1
        )
    )


# ==========================================================
# 长消息拆分
# 防止单个 Label 纹理过大
# ==========================================================

def split_message(text, limit=360):

    text = str(text)

    while len(text) > limit:

        cut = text.rfind(
            "\n",
            0,
            limit
        )

        if cut < limit // 3:
            cut = limit

        yield text[:cut]

        text = text[cut:]

        if text.startswith("\n"):
            text = text[1:]

    if text:
        yield text


# ==========================================================
# 主聊天窗口
# ==========================================================

def open_panel(app):

    previous = getattr(
        app,
        "_course_ai_popup",
        None
    )

    # 保留当前运行期间的对话记录及模型配置
    if previous is not None:

        previous.open()

        return

    agent = CourseManagerAgent(
        app.db.path
    )

    try:
        settings = ModelSettings(Path(app.db.path).parent / "ai" / "course_models.json")
    except (OSError, ValueError, AttributeError, TypeError):
        app.notice("AI 配置读取失败", "请检查本机 AI 配置文件，原配置已保留。")
        return
    if settings.config[2]:
        agent.configure(*settings.config)
    state = {
        "busy": False,

        "messages": [],

        "character_count": 0,

        "scroll_event": None,

        "status_event": None,

        "old_keyboard_mode": None,

        "reading": False
    }

    # ======================================================
    # 主布局
    # ======================================================

    root = BoxLayout(
        orientation="vertical",

        padding=[
            dp(7),
            dp(6),
            dp(7),
            dp(6)
        ],

        spacing=dp(7)
    )

    popup = make_popup(
        "AI 智能助手",
        root
    )

    # ======================================================
    # 状态栏
    # ======================================================

    status_card = Card(
        orientation="horizontal",

        size_hint_y=None,
        height=dp(34),

        padding=[
            dp(10),
            dp(4),
            dp(10),
            dp(4)
        ],

        bg=LIGHT_BLUE,

        radius=12
    )

    status = Label(
        text="请先配置 API Key",

        font_name="ChineseFont",
        font_size="12sp",

        color=DARK_BLUE,

        halign="left",
        valign="middle"
    )

    status.bind(
        size=lambda w, *_:
        setattr(w, "text_size", w.size)
    )

    status_card.add_widget(status)

    latest_btn = Button(
        text="回到底部",

        font_name="ChineseFont",
        font_size="12sp",

        size_hint_x=None,

        width=dp(76),

        background_normal="",
        background_down="",

        background_color=(0, 0, 0, 0),

        color=BLUE
    )

    status_card.add_widget(latest_btn)

    # ======================================================
    # 聊天记录滚动区
    # ======================================================

    history_scroll = ScrollView(
        size_hint=(1, 1),

        do_scroll_x=False,
        do_scroll_y=True,

        scroll_distance=dp(8),
        scroll_timeout=200,

        effect_cls=ScrollEffect,

        scroll_type=[
            "content",
            "bars"
        ],

        bar_width=dp(5),

        bar_margin=dp(2),

        bar_color=(
            .20, .47, .83, .80
        ),

        bar_inactive_color=(
            .58, .70, .85, .25
        )
    )

    history_box = BoxLayout(
        orientation="vertical",

        size_hint_y=None,

        spacing=dp(14),

        padding=[
            dp(3),
            dp(10),
            dp(9),
            dp(16)
        ]
    )

    history_box.bind(
        minimum_height=history_box.setter(
            "height"
        )
    )

    history_scroll.add_widget(
        history_box
    )

    # ======================================================
    # 滚动位置管理
    # ======================================================

    def is_near_bottom():

        distance = max(
            0,
            history_box.height
            - history_scroll.height
        )

        if distance <= 0:
            return True

        return (
            history_scroll.scroll_y
            * distance
        ) < dp(75)

    def cancel_auto_scroll(*_):

        event = state.get(
            "scroll_event"
        )

        if event is not None:

            event.cancel()

            state["scroll_event"] = None

    def user_scroll_start(*_):

        cancel_auto_scroll()

        state["reading"] = True

    def user_scroll_stop(*_):

        state["reading"] = (
            not is_near_bottom()
        )

    history_scroll.bind(
        on_scroll_start=user_scroll_start,
        on_scroll_stop=user_scroll_stop
    )

    def scroll_bottom(*_):

        cancel_auto_scroll()

        state["reading"] = False

        def do_scroll(_dt):

            history_scroll.scroll_y = 0

            state["scroll_event"] = None

        state["scroll_event"] = (
            Clock.schedule_once(
                do_scroll,
                .10
            )
        )

    latest_btn.bind(
        on_release=scroll_bottom
    )

    def scroll_to_message(
        message_widget,
        old_offset=None
    ):

        cancel_auto_scroll()

        def do_scroll(_dt):

            total_range = max(
                0,
                history_box.height
                - history_scroll.height
            )

            if total_range <= 0:

                history_scroll.scroll_y = 1

            elif old_offset is not None:

                history_scroll.scroll_y = max(
                    0,
                    min(
                        1,
                        1 - old_offset / total_range
                    )
                )

            elif (
                message_widget.height
                > history_scroll.height
            ):

                # 长回复从消息开头开始阅读
                offset = max(
                    0,
                    history_box.top
                    - message_widget.top
                    - dp(10)
                )

                history_scroll.scroll_y = max(
                    0,
                    min(
                        1,
                        1 - offset / total_range
                    )
                )

            else:

                # 短回复显示在底部
                history_scroll.scroll_y = 0

            state["scroll_event"] = None

        state["scroll_event"] = (
            Clock.schedule_once(
                do_scroll,
                .12
            )
        )

    # ======================================================
    # 状态显示
    # ======================================================

    def refresh_status(*_):

        if state["busy"]:
            return

        if agent.config:

            status.text = (
                "已配置 · 本机查询可用"
            )

            status.color = GREEN

        else:

            status.text = (
                "请先配置 API Key"
            )

            status.color = DARK_BLUE

    # ======================================================
    # 消息复制
    # ======================================================

    def copy_message(text):

        try:

            Clipboard.copy(
                str(text)
            )

            if not state["busy"]:

                status.text = "消息已复制"

                status.color = GREEN

                if state["status_event"]:

                    state["status_event"].cancel()

                state["status_event"] = (
                    Clock.schedule_once(
                        refresh_status,
                        1.5
                    )
                )

        except Exception:

            app.notice(
                "复制失败",
                "当前设备无法访问剪贴板。"
            )

    # ======================================================
    # 聊天气泡
    # ======================================================

    def append_message(
        text,
        role="assistant",
        force_scroll=False
    ):

        text = str(text).strip()

        if not text:

            text = "暂无返回内容。"

        # 保留原有界面文本长度限制
        if len(text) > 60000:

            text = (
                text[:59950]
                + "\n\n内容过长，已截断显示。"
            )

        was_near_bottom = (
            is_near_bottom()
        )

        old_range = max(
            0,
            history_box.height
            - history_scroll.height
        )

        old_offset = (
            1 - history_scroll.scroll_y
        ) * old_range

        is_user = role == "user"

        if role == "user":

            name = "我"

            bubble_color = BLUE

            text_color = WHITE

            name_color = BLUE

        elif role == "local":

            name = "本机查询"

            bubble_color = LIGHT_GREEN

            text_color = TEXT

            name_color = GREEN

        elif role == "error":

            name = "提示"

            bubble_color = LIGHT_RED

            text_color = RED

            name_color = RED

        else:

            name = "AI 助手"

            bubble_color = WHITE

            text_color = TEXT

            name_color = BLUE

        # 外层对齐容器
        message_row = BoxLayout(
            orientation="horizontal",

            size_hint_y=None,

            spacing=dp(3)
        )

        message_column = BoxLayout(
            orientation="vertical",

            size_hint_x=.92,

            size_hint_y=None,

            spacing=dp(4)
        )

        message_column.bind(
            minimum_height=message_column.setter(
                "height"
            )
        )

        message_column.bind(
            height=message_row.setter(
                "height"
            )
        )

        # 消息名称
        name_label = Label(
            text=name,

            font_name="ChineseFont",
            font_size="12sp",

            bold=True,

            size_hint_y=None,
            height=dp(21),

            halign=(
                "right"
                if is_user
                else "left"
            ),

            valign="middle",

            color=name_color
        )

        name_label.bind(
            size=lambda w, *_:
            setattr(w, "text_size", w.size)
        )

        message_column.add_widget(
            name_label
        )

        # 气泡主体
        bubble = Card(
            orientation="vertical",

            size_hint_y=None,

            padding=[
                dp(16),
                dp(13),
                dp(16),
                dp(13)
            ],

            spacing=dp(1),

            radius=20,

            bg=bubble_color
        )

        bubble.bind(
            minimum_height=bubble.setter(
                "height"
            )
        )

        # 长文本分块显示
        for part in split_message(text):

            bubble.add_widget(
                ChatLabel(
                    text=part,
                    color=text_color,
                    font_size="14sp"
                )
            )

        message_column.add_widget(
            bubble
        )

        # 时间和复制按钮
        footer = BoxLayout(
            orientation="horizontal",

            size_hint_y=None,

            height=dp(30),

            spacing=dp(6)
        )

        time_label = Label(
            text=datetime.now().strftime(
                "%H:%M"
            ),

            font_name="ChineseFont",
            font_size="11sp",

            color=SECONDARY,

            halign="left",
            valign="middle"
        )

        time_label.bind(
            size=lambda w, *_:
            setattr(w, "text_size", w.size)
        )

        footer.add_widget(
            time_label
        )

        copy_btn = Button(
            text="复制",

            font_name="ChineseFont",
            font_size="12sp",

            size_hint_x=None,

            width=dp(62),

            background_normal="",
            background_down="",

            background_color=(
                0, 0, 0, 0
            ),

            color=BLUE
        )

        copy_btn.bind(
            on_release=lambda *_:
            copy_message(text)
        )

        footer.add_widget(
            copy_btn
        )

        message_column.add_widget(
            footer
        )

        # 用户靠右，AI靠左
        spacer = Widget(
            size_hint_x=.12
        )

        if is_user:

            message_row.add_widget(
                spacer
            )

            message_row.add_widget(
                message_column
            )

        else:

            message_row.add_widget(
                message_column
            )

            message_row.add_widget(
                spacer
            )

        history_box.add_widget(
            message_row
        )

        state["messages"].append(
            (message_row, len(text))
        )

        state["character_count"] += len(text)

        # 限制界面历史消息数量
        # 不改变 Agent 内部的会话管理
        while (
            len(state["messages"]) > 1
            and (
                state["character_count"] > 60000
                or len(state["messages"]) > 150
            )
        ):

            old_widget, old_length = (
                state["messages"].pop(0)
            )

            old_offset = max(
                0,
                old_offset
                - old_widget.height
                - history_box.spacing
            )

            history_box.remove_widget(
                old_widget
            )

            state["character_count"] -= (
                old_length
            )

        # 新消息滚动策略
        if (
            force_scroll
            or (
                was_near_bottom
                and not state["reading"]
            )
        ):

            scroll_to_message(
                message_row
            )

        else:

            # 用户正在浏览历史消息，保持阅读位置
            scroll_to_message(
                message_row,
                old_offset=old_offset
            )

    # ======================================================
    # 欢迎消息
    # ======================================================

    def show_welcome():

        append_message(
            (
                "今天想了解什么？\n\n"
                "点击「本机查询」离线查看课程、工资和学生统计。"
                "在线提问前，请在「AI 设置」填写 API Key。"
            ),
            "assistant",
            True
        )

    # ======================================================
    # 后台任务
    # ======================================================

    def start_task(
        task,
        description,
        role="assistant"
    ):

        if state["busy"]:
            return

        state["busy"] = True

        status.text = description

        status.color = BLUE

        send_button.disabled = True

        def worker():

            result_role = role

            try:

                answer = task()

            except (
                AssistantError,
                NoCoursesError
            ) as exc:

                answer = str(exc)

                result_role = "error"

            except ValueError:

                answer = (
                    "查询参数或返回数据格式错误。"
                    "请检查日期及课程数据。"
                )

                result_role = "error"

            except ArithmeticError:

                answer = (
                    "学生课时费分摊异常，"
                    "请检查是否存在缺少姓名的课程。"
                )

                result_role = "error"

            except Exception:

                answer = (
                    "请求失败，请检查网络、"
                    "模型配置或本机课程记录。"
                )

                result_role = "error"

            def finish(_dt):

                state["busy"] = False

                send_button.disabled = False

                refresh_status()

                append_message(
                    answer,
                    result_role
                )

            Clock.schedule_once(
                finish,
                0
            )

        try:

            threading.Thread(
                target=worker,
                daemon=True,
                name="course-ai-worker"
            ).start()

        except Exception:

            state["busy"] = False

            send_button.disabled = False

            status.text = "无法启动后台查询"

            status.color = RED

    # ======================================================
    # 本机离线查询
    # ======================================================

    def open_local_query():

        if state["busy"]:

            app.notice(
                "请稍候",
                "当前查询尚未结束。"
            )

            return

        question.focus = False

        box = app.column(
            dp(10)
        )

        box.padding = dp(12)

        box.add_widget(
            app.label(
                "本机查询无需网络连接",
                color=GREEN,
                font_size="14sp"
            )
        )

        box.add_widget(
            app.label(
                "查询类型",
                font_size="13sp"
            )
        )

        query_type = Spinner(
            text=(
                "当日课程"
                if "当日课程" in VIEWS
                else next(iter(VIEWS), "")
            ),

            values=list(
                VIEWS.keys()
            ),

            option_cls=ChineseSpinnerOption,

            font_name="ChineseFont",
            font_size="14sp",

            size_hint_y=None,

            height=dp(46),

            background_normal="",
            background_down="",

            background_color=LIGHT_BLUE,

            color=DARK_BLUE
        )

        box.add_widget(
            query_type
        )

        box.add_widget(
            app.label(
                "查询日期（年-月-日）",
                font_size="13sp"
            )
        )

        query_date = field(
            "YYYY-MM-DD",
            date.today().isoformat()
        )

        box.add_widget(
            query_date
        )

        # 调用 main.py 中已经存在的日期选择器
        if hasattr(
            app,
            "open_date_picker"
        ):

            class DateAdapter:

                def __init__(self, widget):

                    self.input = widget

                @property
                def text(self):

                    return self.input.text

            adapter = DateAdapter(
                query_date
            )

            box.add_widget(
                app.button(
                    "打开日历选择日期",
                    lambda: app.open_date_picker(
                        adapter
                    ),
                    42,
                    "soft"
                )
            )

        box.add_widget(
            app.label(
                "学生姓名（按需填写）",
                font_size="13sp"
            )
        )

        student_name = field(
            "查询学生详情时填写"
        )

        box.add_widget(
            student_name
        )

        scroll = ScrollView(
            do_scroll_x=False,

            scroll_distance=dp(8),

            scroll_timeout=200,

            bar_width=dp(4)
        )

        scroll.add_widget(box)

        dialog = make_popup(
            "本机课程查询",
            scroll,
            (.94, .82)
        )

        def query_local():

            if state["busy"]:
                return

            label = query_type.text

            day = query_date.text.strip()

            name = student_name.text.strip()

            dialog.dismiss()

            summary = (
                f"本机查询：{label}\n"
                f"日期：{day}"
            )

            if name:

                summary += (
                    f"\n学生：{name}"
                )

            append_message(
                summary,
                "user",
                True
            )

            start_task(
                lambda: agent.local_query(
                    label,
                    day,
                    name
                ),

                "正在读取本机课程数据……",

                "local"
            )

        box.add_widget(
            app.button(
                "开始本机查询",
                query_local,
                48,
                "green"
            )
        )

        box.add_widget(
            app.button(
                "取消",
                dialog.dismiss,
                44,
                "gray"
            )
        )

        dialog.open()

    # ======================================================
    # AI 模型设置
    # ======================================================

    def persist(url, model, key):
        try:
            settings.save(url, model, key)
        except (ValueError, OSError):
            app.notice("未保存", "请检查 HTTPS 地址、模型名称和存储权限。")
            return False
        if key:
            agent.configure(*settings.config)
        else:
            agent.config = None
            agent.reset()
        model_btn.text = settings.config[1]
        refresh_status()
        return True

    def choose_model(target=None):
        if state["busy"]:
            app.notice("请稍候", "当前查询尚未结束。")
            return
        question.focus = False
        current = target.text if target is not None else settings.config[1]
        box = app.column(dp(6))
        box.padding = dp(8)
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        scroll.add_widget(box)
        picker = make_popup("选择模型", scroll, (.94, .84))

        def select(name):
            if target is not None:
                target.text = name
            elif not persist(settings.config[0], name, settings.config[2]):
                return
            picker.dismiss()

        for name in settings.models:
            option = app.button(name, lambda n=name: select(n), 46,
                                "blue" if name == current else "gray")
            option.font_size = "13sp"
            option.shorten = True
            option.bind(size=lambda w, *_: setattr(w, "text_size", (w.width-dp(12), None)))
            option.halign = "center"
            box.add_widget(option)
        custom = field("输入自定义模型名称")
        box.add_widget(custom)
        box.add_widget(app.button("使用自定义模型", lambda: select(custom.text.strip())
                                  if custom.text.strip() else setattr(custom, "focus", True), 44, "soft"))
        box.add_widget(app.button("取消", picker.dismiss, 44, "gray"))
        picker.open()
        return picker

    def open_settings():

        if state["busy"]:

            app.notice(
                "请稍候",
                "当前查询尚未结束。"
            )

            return

        question.focus = False

        old = settings.config

        box = app.column(
            dp(9)
        )

        box.padding = dp(12)

        box.add_widget(
            app.label(
                "AI 服务接口",
                color=DARK_BLUE,
                font_size="16sp"
            )
        )

        box.add_widget(
            app.label(
                "API Base URL"
            )
        )

        url_field = field(
            "https://服务地址/v1",
            old[0]
        )

        box.add_widget(url_field)
        box.add_widget(app.button("恢复默认 API 地址", lambda: setattr(url_field, "text", DEFAULT_URL), 44, "soft"))

        box.add_widget(
            app.label(
                "模型名称"
            )
        )

        model_field = field(
            "请输入支持工具调用的模型",
            old[1]
        )

        box.add_widget(model_field)
        box.add_widget(app.button("选择预设或自定义模型", lambda: choose_model(model_field), 44, "soft"))

        box.add_widget(
            app.label(
                "API Key"
            )
        )

        key_field = field(
            "请输入 API Key",
            old[2],
            password=True
        )

        box.add_widget(
            key_field
        )

        privacy = Card(
            orientation="vertical",

            size_hint_y=None,

            padding=dp(12),

            bg=LIGHT_GREEN,

            radius=14
        )

        privacy.bind(
            minimum_height=privacy.setter(
                "height"
            )
        )

        privacy.add_widget(
            ChatLabel(
                text=(
                    "数据与隐私\n\n"
                    "配置保存在本机私有目录，不随课程备份上传。\n"
                    "在线提问会向你设置的服务发送问题、"
                    "近期对话和查询所需的统计数字，"
                    "其中可能包含工资金额。\n"
                    "课程明细和学生排名在手机本地展示。"
                    "你在问题中主动填写的姓名也会发送。"
                ),

                color=(.16, .42, .34, 1),

                font_size="12sp"
            )
        )

        box.add_widget(
            privacy
        )

        scroll = ScrollView(
            do_scroll_x=False,

            scroll_distance=dp(8),

            scroll_timeout=200,

            bar_width=dp(4)
        )

        scroll.add_widget(box)

        dialog = make_popup(
            "AI 服务设置",
            scroll,
            (.94, .86)
        )

        confirmed_host = None

        def save():
            nonlocal confirmed_host
            url = url_field.text.strip()

            model = model_field.text.strip()

            key = key_field.text.strip()

            try:
                host = urlsplit(normalize_base(url)).netloc
                changed = host != urlsplit(old[0]).netloc
            except ValueError:
                app.notice("配置错误", "请填写有效的 HTTPS 接口地址。")
                return
            if changed and key and key == old[2] and host != confirmed_host:
                key_field.text = ""
                app.notice("服务地址已更换", "请为新服务重新填写 API Key，旧密钥不会自动发送。")
                confirmed_host = host
                return
            if persist(url, model, key):
                dialog.dismiss()

        def remove_config():
            if persist(DEFAULT_URL, MODELS[0], ""):
                key_field.text = ""
                dialog.dismiss()

        box.add_widget(
            app.button(
                "确认配置",
                save,
                48,
                "blue"
            )
        )

        box.add_widget(
            app.button(
                "移除当前配置",
                remove_config,
                44,
                "red"
            )
        )

        box.add_widget(
            app.button(
                "取消",
                dialog.dismiss,
                44,
                "gray"
            )
        )

        dialog.open()

    # ======================================================
    # 清空对话
    # ======================================================

    def clear():

        if state["busy"]:

            app.notice(
                "请稍候",
                "查询完成后才能清空对话。"
            )

            return

        question.focus = False

        box = BoxLayout(
            orientation="vertical",

            padding=dp(15),

            spacing=dp(12)
        )

        box.add_widget(
            Label(
                text=(
                    "确定清空全部对话记录吗？\n"
                    "不会删除课程和工资数据。"
                ),

                font_name="ChineseFont",

                font_size="14sp",

                color=TEXT,

                halign="center"
            )
        )

        dialog = make_popup(
            "清空对话",
            box,
            (.88, None)
        )

        dialog.height = dp(225)

        actions = row(46)

        def confirm():

            cancel_auto_scroll()

            agent.reset()

            history_box.clear_widgets()

            state["messages"].clear()

            state["character_count"] = 0

            state["reading"] = False

            question.text = ""

            refresh_status()

            dialog.dismiss()

            show_welcome()

        actions.add_widget(
            app.button(
                "取消",
                dialog.dismiss,
                46,
                "gray"
            )
        )

        actions.add_widget(
            app.button(
                "确认清空",
                confirm,
                46,
                "red"
            )
        )

        box.add_widget(actions)

        dialog.open()

    # ======================================================
    # 发送在线 AI 问题
    # ======================================================

    def send():

        if state["busy"]:
            return

        text = question.text.strip()

        if not text:
            return

        if not agent.config:

            open_settings()

            return

        question.text = ""

        question.focus = False

        append_message(
            text,
            "user",
            True
        )

        start_task(
            lambda: agent.chat(text),

            "AI 正在分析……",

            "assistant"
        )

    # ======================================================
    # 顶部操作栏
    # ======================================================

    model_row = Card(orientation="horizontal", size_hint_y=None, height=dp(48),
                     padding=[dp(5), dp(2)], spacing=dp(4), bg=WHITE, radius=22)
    model_btn = app.button(settings.config[1], choose_model, 44, "soft")
    model_btn.font_size = "13sp"
    model_btn.shorten = True
    model_btn.halign = "center"
    model_btn.bind(size=lambda w, *_: setattr(w, "text_size", (w.width-dp(18), None)))
    model_row.add_widget(model_btn)
    change = app.button("切换", choose_model, 44, "blue")
    change.size_hint_x = None
    change.width = dp(62)
    model_row.add_widget(change)
    root.add_widget(model_row)
    tools = row(44)

    tools.add_widget(
        app.button(
            "本机查询",
            open_local_query,
            42,
            "green"
        )
    )

    tools.add_widget(
        app.button(
            "AI 设置",
            open_settings,
            42,
            "soft"
        )
    )

    tools.add_widget(
        app.button(
            "清空",
            clear,
            42,
            "gray"
        )
    )

    for tool in tools.children:
        tool.font_size = "13sp"
        tool.padding = (0, 0)
    root.add_widget(tools)

    root.add_widget(status_card)

    # 中间区域独立滚动
    root.add_widget(history_scroll)

    # ======================================================
    # 快捷提问
    # ======================================================

    quick_row = row(38)

    def set_question(text):

        if state["busy"]:
            return

        question.text = text

        question.cursor = (
            question.get_cursor_from_index(
                len(text)
            )
        )

        status.text = "已填入问题，点击发送"

        status.color = BLUE

    quick_questions = [
        (
            "今日课程",
            "今天有哪些课程安排？"
        ),
        (
            "本月工资",
            "这个月的工资是多少？"
        ),
        (
            "加班统计",
            "本月一共加班了多少课时？"
        )
    ]

    for caption, prompt in quick_questions:

        quick_row.add_widget(
            app.button(
                caption,

                lambda text=prompt:
                set_question(text),

                38,

                "soft"
            )
        )

    for quick in quick_row.children:
        quick.font_size = "12sp"
        quick.padding = (0, 0)
    root.add_widget(quick_row)

    # ======================================================
    # 固定底部输入区域
    # ======================================================

    input_card = Card(
        orientation="horizontal",

        size_hint_y=None,

        height=dp(60),

        padding=dp(7),

        spacing=dp(7),

        bg=WHITE,

        radius=19
    )

    question = field(
        "输入你的问题……"
    )

    question.background_color = WHITE
    question.bind(
        on_text_validate=lambda *_:
        send()
    )

    input_card.add_widget(
        question
    )

    send_button = app.button(
        "发送",
        send,
        46,
        "blue"
    )

    send_button.size_hint_x = None

    send_button.width = dp(68)

    input_card.add_widget(
        send_button
    )

    root.add_widget(
        input_card
    )

    # ======================================================
    # 返回
    # ======================================================

    def close_panel():

        question.focus = False

        popup.dismiss()

    back_btn = app.button(
        "返回",
        close_panel,
        40,
        "gray"
    )

    root.add_widget(
        back_btn
    )

    # ======================================================
    # Android 键盘适配
    # ======================================================

    def on_question_focus(
        instance,
        focused
    ):

        if focused:

            quick_row.height = 0

            quick_row.opacity = 0

            quick_row.disabled = True

            if is_near_bottom():

                scroll_bottom()

        else:

            quick_row.height = dp(38)

            quick_row.opacity = 1

            quick_row.disabled = False

    question.bind(
        focus=on_question_focus
    )

    def on_popup_open(*_):

        if platform == "android":

            try:

                state["old_keyboard_mode"] = (
                    Window.softinput_mode
                )

                Window.softinput_mode = (
                    "below_target"
                )

            except Exception:

                pass

        refresh_status()

    def on_popup_dismiss(*_):

        question.focus = False

        if platform == "android":

            try:

                old_mode = state.get(
                    "old_keyboard_mode"
                )

                if old_mode is not None:

                    Window.softinput_mode = (
                        old_mode
                    )

            except Exception:

                pass

    popup.bind(
        on_open=on_popup_open,

        on_dismiss=on_popup_dismiss
    )

    # ======================================================
    # 初始化
    # ======================================================

    app._course_ai_popup = popup

    show_welcome()

    popup.open()
