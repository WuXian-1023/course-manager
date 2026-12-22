# -*- coding: utf-8 -*-
"""Kivy 纯矢量图形 UI 组件库（无需外部图片，Android 高清自适应）。"""

from kivy.utils import get_color_from_hex
from kivy.graphics import Rectangle
from kivy.core.text import Label as CoreLabel
from kivy.metrics import dp, sp

from calendar_logic import lanes, slot_at


from kivy.uix.widget import Widget
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.label import Label
from kivy.graphics import Color, RoundedRectangle, Ellipse, Line


# 学科主题色映射（用于课程卡片左侧彩条）
SUBJECT_COLORS = {
    "数学": (0.20, 0.48, 0.88, 1),
    "语文": (0.88, 0.38, 0.42, 1),
    "英语": (0.56, 0.38, 0.86, 1),
    "物理": (0.14, 0.60, 0.78, 1),
    "化学": (0.10, 0.64, 0.52, 1),
    "生物": (0.28, 0.68, 0.36, 1),
}


def get_subject_color(subject):
    return SUBJECT_COLORS.get(str(subject), (0.36, 0.52, 0.78, 1))


class HeroBanner(BoxLayout):
    """带几何半透明光晕装饰圆的顶部横幅卡片。"""

    def __init__(self, bg=(0.12, 0.25, 0.48, 1), radius=22, **kwargs):
        super().__init__(**kwargs)
        self._radius = dp(radius)
        with self.canvas.before:
            Color(*bg)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self._radius])
            # 右上角柔和装饰大圆
            Color(1, 1, 1, 0.07)
            self._circle_tr = Ellipse()
            # 左下角柔和装饰小圆
            Color(0.45, 0.75, 1.0, 0.10)
            self._circle_bl = Ellipse()
            # 顶部细高光边框
            Color(1, 1, 1, 0.14)
            self._border = Line(width=dp(1))
        self.bind(pos=self._redraw, size=self._redraw)

    def _redraw(self, *_):
        x, y = self.pos
        w, h = self.size
        self._bg_rect.pos = (x, y)
        self._bg_rect.size = (w, h)
        r1 = dp(120)
        self._circle_tr.pos = (x + w - r1 * 0.68, y + h - r1 * 0.62)
        self._circle_tr.size = (r1, r1)
        r2 = dp(90)
        self._circle_bl.pos = (x - r2 * 0.32, y - r2 * 0.35)
        self._circle_bl.size = (r2, r2)
        self._border.rounded_rectangle = (x, y, w, h, self._radius)


# 坐标使用 24 × 24 设计网格，保持触控区与图形尺寸独立。
_PATHS = {
    "home": [(3,11,12,3,21,11), (5,10,5,21,10,21,10,14,14,14,14,21,19,21,19,10)],
    "plus": [(4,12,20,12), (12,4,12,20)],
    "add": [(8,12,16,12), (12,8,12,16)],
    "list": [(8,8,16,8), (8,12,16,12), (8,16,13,16)],
    "calendar": [(4,9,20,9), (8,3,8,6), (16,3,16,6), (9,15,11,17,15,13)],
    "template": [(5,21,5,4,6,3,18,3,19,4,19,21,12,17,5,21), (9,8,15,8)],
    "salary": [(8,8,12,12,16,8), (8,12,16,12), (9,15,15,15), (12,12,12,18)],
    "cloud": [(8,15,12,11,16,15), (12,11,12,21)],
    "clock": [(12,6,12,12,16,14)],
    "ai": [(10,4,12,10,18,12,12,14,10,21,8,14,2,12,8,10,10,4),
           (17,4,21,4), (19,2,19,6)],
    "filter": [(3,7,8,7),(12,7,21,7),(3,17,13,17),(17,17,21,17)],
    "previous": [(15,5,8,12,15,19)],
    "next": [(9,5,16,12,9,19)],
    "back": [(11,5,4,12,11,19), (4,12,21,12)],
    "export": [(12,3,12,15),(7,10,12,15,17,10),(4,15,4,20,20,20,20,15)],
    "edit": [(4,20,5,15,17,3,21,7,9,19,4,20),(14,6,18,10),(14,20,21,20)],
    "delete": [(3,6,21,6),(9,6,9,3,15,3,15,6),(5,6,6,21,18,21,19,6),
               (10,10,10,17),(14,10,14,17)],
    "refresh": [(20,4,20,10,14,10),(4,20,4,14,10,14)],
    "settings": [(12,2,14,2,15,5,18,5,21,9,19,12,21,15,18,19,15,19,14,22,
                  10,22,9,19,6,19,3,15,5,12,3,9,6,5,9,5,10,2,12,2)],
    "stats_all": [(4,20,4,12),(11,20,11,4),(18,20,18,9)],
}


def draw_symbol(name, cx, cy, size, color, stroke=1.5):
    name = "calendar" if name == "stats_month" else name
    unit = size / 24
    # Kivy 的宽线向中心线两侧扩展，实际笔画为两倍半宽。
    style = dict(width=dp(stroke)/2, cap="round", joint="round")

    def coords(values):
        return [cx+(v-12)*unit if i%2 == 0 else cy+(12-v)*unit for i,v in enumerate(values)]

    Color(*color)
    for path in _PATHS.get(name, ()):
        Line(points=coords(path), **style)
    if name in ("salary", "clock", "add", "settings"):
        Line(circle=(cx,cy,(3.5 if name == "settings" else 9.5)*unit), **style)
    if name in ("calendar", "list"):
        Line(rounded_rectangle=(cx-8*unit,cy-9*unit,16*unit,
                                (16 if name=="calendar" else 18)*unit,3*unit), **style)
    if name == "filter":
        for x,y in ((10,7),(15,17)):
            Line(circle=(*coords((x,y)),2*unit), **style)
    if name == "cloud":
        for curve in [(6,18,0,17,1,9,6,9),(6,9,7,1,17,1,18,9),(18,9,24,10,23,18,18,18)]:
            Line(bezier=coords(curve), **style)
    if name == "refresh":
        for curve in [(4,9,7,1,17,2,20,10),(20,15,17,23,7,22,4,14)]:
            Line(bezier=coords(curve), **style)


def button_symbol(button, name):
    """优先保留原文字，空间不足时省略装饰图标。"""
    icon = VectorIconBadge(name, accent=button.color, badge_size=19, show_badge=False)
    button.add_widget(icon)

    def align(*_):
        available = (button.width-button.texture_size[0])/2
        icon.opacity = int(not button.text or available >= dp(25))
        icon.center = (button.center_x if not button.text else button.x+available-dp(12),
                       button.center_y)
    button.bind(pos=align, size=align, texture_size=align)
    align()


class VectorIconBadge(Widget):
    """纯 Canvas 绘制的圆角矢量图标徽章。
    支持 icon_type: 'add', 'list', 'calendar', 'template', 'salary', 'cloud', 'clock', 'ai', 'stats_all', 'stats_month'
    """

    def __init__(self, icon_type="add", accent=(0.2, 0.48, 0.88, 1), bg=(1, 1, 1, 0.88), badge_size=50, **kwargs):
        self.show_badge = kwargs.pop("show_badge", True)
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("size", (dp(badge_size), dp(badge_size)))
        super().__init__(**kwargs)
        self.icon_type = icon_type
        self.accent = accent
        self.bg = bg
        self.bind(pos=self._draw, size=self._draw)
        self._draw()

    def _draw(self, *_):
        self.canvas.clear()
        x, y = self.pos
        w, h = self.size
        cx, cy = x + w / 2.0, y + h / 2.0
        with self.canvas:
            if self.show_badge:
                Color(*self.bg)
                RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
            size = min(w,h) * (.60 if self.show_badge else 1)
            draw_symbol(self.icon_type, cx, cy, size, self.accent,
                        1.7 if getattr(self, "active", False) else 1.5)


class FloatingNavBar(BoxLayout):
    """带柔和阴影与描边的悬浮式底部导航容器。"""

    def __init__(self, **kwargs):
        kwargs.setdefault("orientation", "horizontal")
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(76))
        kwargs.setdefault("spacing", dp(3))
        kwargs.setdefault("padding", [dp(6), dp(6), dp(6), dp(6)])
        super().__init__(**kwargs)

        with self.canvas.before:
            Color(0.12, 0.20, 0.34, 0.10)
            self._shadow = RoundedRectangle(
                radius=[dp(23)]
            )
            Color(1, 1, 1, 1)
            self._background = RoundedRectangle(
                radius=[dp(23)]
            )
            Color(.55, .66, .81, 1)
            self._border = Line(width=dp(.85))
            Color(.32, .51, .77, .72)
            self._top = Line(width=dp(1.05), cap="round")

        self.bind(pos=self._redraw, size=self._redraw)
        self._redraw()

    def _redraw(self, *_):
        x, y = self.pos
        w, h = self.size
        self._top.points = [x+dp(23), y+h, x+w-dp(23), y+h]
        self._shadow.pos = (x, y - dp(3))
        self._shadow.size = (w, h)
        self._background.pos = self.pos
        self._background.size = self.size
        self._border.rounded_rectangle = (x, y, w, h, dp(23))


class BottomNavTab(ButtonBehavior, BoxLayout):
    """可交互的底部导航项：Canvas 矢量图标、文字与选中胶囊态。"""

    ACTIVE_COLOR = (.08, .34, .76, 1)
    INACTIVE_COLOR = (.37, .43, .53, 1)

    def __init__(
        self,
        title,
        icon_type,
        active=False,
        font_name="Roboto",
        **kwargs
    ):
        kwargs.setdefault("orientation", "vertical")
        kwargs.setdefault("spacing", 0)
        kwargs.setdefault("padding", [dp(2), dp(3), dp(2), dp(3)])
        super().__init__(**kwargs)
        self.title = title
        self.icon_type = icon_type
        self.active = bool(active)

        with self.canvas.before:
            self._active_color = Color(0, 0, 0, 0)
            self._active_background = RoundedRectangle(
                radius=[dp(17)]
            )
            self._active_border_color = Color(0, 0, 0, 0)
            self._active_border = Line(width=dp(0.7))

        self.add_widget(Widget(size_hint_y=1))
        self.icon = VectorIconBadge(
            icon_type=icon_type,
            accent=self.ACTIVE_COLOR,
            bg=(0, 0, 0, 0),
            badge_size=25, pos_hint={"center_x": .5},
            show_badge=False
        )
        self.add_widget(self.icon)
        self.label = Label(
            text=title,
            font_name=font_name,
            font_size="11sp",
            size_hint=(1, None),
            height=dp(16),
            color=self.ACTIVE_COLOR,
            halign="center",
            valign="middle"
        )
        self.label.bind(size=lambda label, size: setattr(label, "text_size", size))
        self.add_widget(self.label)
        self.add_widget(Widget(size_hint_y=1))

        self.bind(pos=self._redraw, size=self._redraw)
        self.set_active(active)

    def set_active(self, active):
        self.active = bool(active)
        color = self.ACTIVE_COLOR if self.active else self.INACTIVE_COLOR
        self.icon.active = self.label.bold = self.active
        self.icon.accent = color
        self.icon._draw()
        self.label.color = color
        self._active_color.rgba = (
            (.83, .90, 1, 1)
            if self.active
            else (0, 0, 0, 0)
        )
        self._active_border_color.rgba = (
            (.32, .55, .95, .76)
            if self.active
            else (0, 0, 0, 0)
        )

    def _redraw(self, *_):
        x, y = self.pos
        w, h = self.size
        self._active_background.pos = self.pos
        self._active_background.size = self.size
        self._active_border.rounded_rectangle = (x, y, w, h, dp(17))


class SalaryBreakdownBar(Widget):
    """工资构成三色横向可视化分段进度条（固定工资 / 课时费 / 信息费）。"""

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint_y", None)
        kwargs.setdefault("height", dp(16))
        super().__init__(**kwargs)
        self.segments = [
            (1.0, (0.86, 0.90, 0.96, 1)),
        ]
        self.bind(pos=self._draw, size=self._draw)

    def set_values(self, fixed_salary, lesson_salary, info_fee):
        values = [
            max(0.0, float(fixed_salary)),
            max(0.0, float(lesson_salary)),
            max(0.0, float(info_fee)),
        ]
        total = sum(values)
        self.segments = [
            (
                value / total if total else 0.0,
                color
            )
            for value, color in zip(
                values,
                (
                    (0.20, 0.48, 0.86, 1),
                    (0.10, 0.64, 0.50, 1),
                    (0.94, 0.60, 0.18, 1),
                )
            )
        ]
        self._draw()

    def _draw(self, *_):
        self.canvas.clear()
        x, y = self.pos
        w, h = self.size
        radius = h / 2.0
        with self.canvas:
            Color(0.91, 0.94, 0.98, 1)
            RoundedRectangle(pos=(x, y), size=(w, h), radius=[radius])
            cursor = x
            for ratio, color in self.segments:
                seg_w = w * max(0.0, ratio)
                if seg_w >= dp(2):
                    Color(*color)
                    RoundedRectangle(
                        pos=(cursor, y),
                        size=(seg_w, h),
                        radius=[min(dp(5), radius)]
                    )
                cursor += seg_w



class CalendarDay(ButtonBehavior, BoxLayout):
    """月历日期按钮。今天的描边独立于选中状态。"""

    def __init__(self, day, count, today, accent, font_name, **kwargs):
        super().__init__(orientation="vertical", **kwargs)
        self.accent = accent
        self.today = today
        with self.canvas.before:
            self.fill = Color(0, 0, 0, 0)
            self.tile = RoundedRectangle(radius=[dp(11)])
            self.outline = Color(0, 0, 0, 0)
            self.edge = Line(width=dp(1.1))
        self.number = Label(text=str(day), font_name=font_name,
                            font_size="15sp", bold=True)
        self.add_widget(self.number)
        self.marker = Label(text=f"{count}节" if count else "",
                            font_name=font_name, font_size="10sp",
                            size_hint_y=None, height=dp(17))
        self.add_widget(self.marker)
        self.bind(pos=self._layout_tile, size=self._layout_tile)
        self._layout_tile()
        self.set_selected(False)

    def _layout_tile(self, *_):
        self.tile.pos, self.tile.size = self.pos, self.size
        self.edge.rounded_rectangle = (*self.pos, *self.size, dp(11))

    def set_selected(self, selected):
        self.fill.rgba = self.accent if selected else (0.95, 0.97, 1, 1)
        self.outline.rgba = (0.96, 0.59, 0.16, 1) if self.today else (0, 0, 0, 0)
        self.number.color = (1, 1, 1, 1) if selected else (0.12, 0.17, 0.25, 1)
        self.marker.color = (1, 1, 1, 1) if selected else self.accent


# 日历专用主题，避免改变其他页面的 COLORS。
def _palette(values):
    return {name: get_color_from_hex(value) for name, value in values.items()}


CALENDAR_THEMES = {
    "light": _palette(dict(bg="F8F9FA", card="FFFFFF", primary="4285F4", text="202124",
                           muted="5F6368", line="DADCE0", selected="E8F0FE", danger="EA4335",
                           lesson="D5F2E2", ink="125538", plan="A142F4")),
    "dark": _palette(dict(bg="12151C", card="1E2430", primary="8AB4F8", text="E8EAED",
                          muted="BDC1C6", line="394150", selected="263D60", danger="F28B82",
                          lesson="174933", ink="C2F7DA", plan="D3AEFF")),
}
CAL = CALENDAR_THEMES["light"].copy()
EVENT_COLORS = _palette(dict(course="34A853", work="4285F4", life="FBBC04",
                             important="EA4335", personal="A142F4", other="12A4A6"))


def calendar_background(widget, color, radius=16):
    with widget.canvas.before:
        tint = Color(*color)
        rect = RoundedRectangle(radius=[dp(radius)])

    def resize(*_):
        rect.pos, rect.size = widget.pos, widget.size

    widget.bind(pos=resize, size=resize)
    resize()
    return tint


class CalendarIcon(ButtonBehavior, Widget):
    def __init__(self, icon, size_dp=44, **kwargs):
        super().__init__(size_hint=(None, None), size=(dp(size_dp), dp(size_dp)), **kwargs)
        self.icon = icon
        self.bind(pos=self.draw, size=self.draw, state=self.draw)
        self.draw()

    def draw(self, *_):
        self.canvas.clear()
        x, y = self.x + self.width/2, self.y + self.height/2
        r = dp(6)
        with self.canvas:
            if self.icon == "add":
                Color(0, 0, 0, .12)
                Ellipse(pos=(self.x, self.y - dp(2)), size=self.size)
                Color(*CAL["primary" if self.state == "normal" else "ink"])
                Ellipse(pos=self.pos, size=self.size)
                draw_symbol("plus", x, y, dp(32), (1,1,1,1), 1.7)
                return
            draw_symbol(self.icon, x, y, dp(23), CAL["text" if self.state == "normal" else "primary"])


def event_color(event):
    return get_color_from_hex(event["color"]) if event.get("color") else EVENT_COLORS[event["category"]]


class DateTile(ButtonBehavior, Widget):
    def __init__(self, day, today, adjacent, holiday, rows, **kwargs):
        super().__init__(**kwargs)
        self.day, self.today, self.adjacent = day, today, adjacent
        self.holiday = holiday
        self.colors = [event_color(r["_event"]) if "_event" in r else EVENT_COLORS["course"] for r in rows]
        self.dots = ["_plan" in r for r in rows]
        self.selected = False
        self.bind(pos=self.draw, size=self.draw)
        self.draw()

    def set_selected(self, value):
        self.selected = value
        self.draw()

    def draw(self, *_):
        self.canvas.clear()
        cx, cy = self.center_x, self.top - dp(20)
        with self.canvas:
            if self.selected:
                Color(*CAL["selected"])
                RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
            if self.today:
                Color(*CAL["primary"])
                Ellipse(pos=(cx-dp(16), cy-dp(16)), size=(dp(32), dp(32)))
            color = CAL["muted"] if self.day.weekday() >= 5 else CAL["text"]
            if self.adjacent:
                color = (*CAL["muted"][:3], .55)
            _caption(str(self.day.day), cx, cy, 14, CAL["card"] if self.today else color)
            if self.holiday:
                _caption("休", cx, self.y+dp(8), 10, CAL["danger"])
            n = min(3, len(self.dots))
            y = self.y + dp(18 if self.holiday else 14)
            for i, plan in enumerate(self.dots[:3]):
                x = cx + (i-(n-1)/2)*dp(7) - (dp(4) if len(self.dots)>3 else 0)
                if plan:
                    Color(*CAL["plan"])
                    Line(circle=(x, y, dp(2.3)), width=dp(.8))
                else:
                    Color(*self.colors[i])
                    Ellipse(pos=(x-dp(2.5), y-dp(2.5)), size=(dp(5), dp(5)))
            if len(self.dots) > 3:
                Color(*CAL["muted"])
                x = cx + dp(11)
                Line(points=[x-dp(3), y, x+dp(3), y], width=dp(.8))
                Line(points=[x, y-dp(3), x, y+dp(3)], width=dp(.8))


def _caption(text, x, y, size, color, limit=None):
    label = CoreLabel(text=text, font_name="ChineseFont", font_size=sp(size))
    label.refresh()
    w, h = label.texture.size
    if limit and (w > limit[0] or h > limit[1]):
        return
    Color(*color)
    Rectangle(texture=label.texture, pos=(round(x-w/2), round(y-h/2)), size=(w, h))


class WeekTimeline(Widget):
    hour = dp(68)
    gutter = dp(36)

    def __init__(self, days, selected, **kwargs):
        super().__init__(size_hint_y=None, height=self.hour * 24 + dp(80), **kwargs)
        self.days, self.selected = days, selected
        self.blocks = []
        self.bind(pos=self.draw, size=self.draw)
        self.draw()

    @property
    def col(self):
        return max(1, (self.width-self.gutter)/7)

    def draw(self, *_):
        self.canvas.clear()
        self.blocks.clear()
        with self.canvas:
            Color(*CAL["card"])
            Rectangle(pos=self.pos, size=self.size)
            left = self.x + self.gutter
            Color(*CAL["selected"])
            Rectangle(pos=(left+self.selected.weekday()*self.col, self.y),
                      size=(self.col, self.height))
            Color(*CAL["line"])
            for i in range(8):
                x = left+i*self.col
                Line(points=[x, self.y, x, self.top])
            for hour in range(24):
                y = self.top-hour*self.hour
                _caption(f"{hour:02}:00", self.x+self.gutter/2, min(self.top-dp(9), y),
                         10, CAL["muted"])
                Color(*CAL["line"])
                Line(points=[left, y, self.right, y])
                Color(*CAL["line"][:3], .45)
                Line(points=[left, y-self.hour/2, self.right, y-self.hour/2])
            for day, rows in self.days.items():
                for row, start, end, index, count in lanes(rows):
                    lane = self.col/count
                    x = left + day.weekday()*self.col + index*lane
                    y = self.top - end*self.hour/60
                    w, h = max(lane*.8, lane-dp(2)), (end-start)*self.hour/60
                    self.blocks.append((x, y, lane, h, row))
                    self._block(row, x+(lane-w)/2, y, w, h)
        from datetime import datetime
        self.now(datetime.now())

    def _block(self, row, x, y, w, h):
        plan = "_plan" in row
        personal = "_event" in row
        color = event_color(row["_event"]) if personal else EVENT_COLORS["course"]
        accent = CAL["text"] if personal else CAL["plan"] if plan else CAL["ink"]
        fill = [.82*b + .18*c for b,c in zip(CAL["card"][:3], color[:3])] + [1] if personal else CAL["card"] if plan else CAL["lesson"]
        Color(*fill)
        RoundedRectangle(pos=(x, y), size=(w, h), radius=[min(dp(6), w/3, h/3)])
        Color(*(accent if plan else color))
        if plan:
            Line(rectangle=(x, y, w, h), dash_length=dp(4), dash_offset=dp(2))
        else:
            if personal:
                Rectangle(pos=(x, y+h-min(dp(3), h)), size=(w, min(dp(3), h)))
            else:
                Rectangle(pos=(x, y), size=(min(dp(3), w), h))
        if w < dp(15) and h >= dp(10):
            Color(*accent)
            Ellipse(pos=(x+w/2-dp(2), y+h-dp(7)), size=(dp(4), dp(4)))
        if w < dp(15) or h < dp(16):
            return
        n = max(1, int((w-dp(4))/sp(11)))
        lines = [row["学科"][:n], row["学生姓名"][:n], row["开始时间"]]
        for i, text in enumerate(lines):
            if text and h >= dp(18+i*16):
                _caption(text, x+w/2+dp(1), y+h-dp(10+i*16), 11, accent, (w-dp(3), dp(17)))

    def now(self, instant):
        self.canvas.after.clear()
        if instant.date() in self.days:
            x = self.x+self.gutter+instant.weekday()*self.col
            y = self.top-(instant.hour+instant.minute/60)*self.hour
            with self.canvas.after:
                Color(*CAL["danger"])
                Line(points=[x, y, x+self.col, y], width=dp(1))
                Ellipse(pos=(x-dp(3), y-dp(3)), size=(dp(6), dp(6)))

    def hit(self, x, y):
        index = int((x-self.x-self.gutter)//self.col)
        if not 0 <= index < 7 or not 0 <= self.top-y < self.hour*24:
            return None
        day = list(self.days)[index]
        hits = [r for bx, by, w, h, r in self.blocks
                if by <= y < by+h and bx <= x < bx+w]
        return day, slot_at((self.top-y)/(24*self.hour)), hits
