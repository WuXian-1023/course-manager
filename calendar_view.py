"""课程日历页面。正式课程的写操作全部交回 CourseApp。"""
import json
from sqlite3 import DatabaseError
from datetime import date, datetime, timedelta

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput

from calendar_events import CATEGORIES, segments, FREQUENCIES, parse_rule
from ui_graphics import event_color
from calendar_logic import Gesture, agenda, minutes, visible_dates
from ui_graphics import CAL, CALENDAR_THEMES, CalendarIcon, DateTile, WeekTimeline, calendar_background

FONT = "ChineseFont"
WEEK = "一二三四五六日"


def strip(height=44):
    return BoxLayout(size_hint_y=None, height=dp(height), spacing=dp(4))


def action(text, callback, active=False, size=14, **kw):
    btn = Button(text=text, font_name=FONT, font_size=f"{size}sp",
                 color=CAL["primary" if active else "text"], bold=active, background_normal="",
                 background_down="", background_color=(0, 0, 0, 0), **kw)
    calendar_background(btn, CAL["selected" if active else "card"], 20)
    btn.bind(on_release=lambda *_: callback(),
             state=lambda w, state: setattr(w, "opacity", .65 if state == "down" else 1))
    return btn


class CalendarScroll(ScrollView):
    """在视口内统一判定手势，只在轻触结束时将坐标交给内容区。"""

    def __init__(self, navigate, tap):
        super().__init__(do_scroll_x=False, bar_width=dp(2))
        self.navigate, self.tap = navigate, tap
        self.pointer = None

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        if touch.is_mouse_scrolling:
            return super().on_touch_down(touch)
        if self.pointer is None:
            self.pointer = touch
            self.gesture = Gesture()
            self.start = touch.pos
            self.initial = self.scroll_y
            touch.grab(self)
        return True

    def delta(self, touch):
        return tuple((v-s)/dp(1) for v, s in zip(touch.pos, self.start))

    def on_touch_move(self, touch):
        if touch is not self.pointer:
            return False
        dx, dy = self.delta(touch)
        if self.gesture.move(dx, dy) == "y":
            span = self.children[0].height - self.height
            if span > 0:
                self.scroll_y = min(1, max(0, self.initial - dp(dy)/span))
        return True

    def on_touch_up(self, touch):
        if touch is not self.pointer:
            return False
        self.pointer = None
        touch.ungrab(self)
        result = self.gesture.release(*self.delta(touch))
        if result == "tap" and self.collide_point(*touch.pos):
            self.tap(*self.to_local(*touch.pos))
        elif result in ("next", "previous"):
            self.navigate(1 if result == "next" else -1)
        return True


class CalendarView(FloatLayout):
    def __init__(self, app, hours, shift):
        super().__init__()
        self.app, self.hours, self.shift = app, hours, shift
        self.weekly = self.plans = False
        self.timer = self.timeline = None
        self.cache = {}
        self.kind = "全部"
        self.days = {}
        self.body = BoxLayout(orientation="vertical", spacing=dp(4), pos_hint={"x": 0, "y": 0})
        self.add_widget(self.body)
        self.filter = TextInput(hint_text="教师姓名（留空显示全部）", multiline=False,
                                font_name=FONT, font_size="14sp", height=dp(46),
                                padding=(dp(8), dp(10)), size_hint_y=None)
        self.current_only = False
        self.filter.bind(text=lambda *_: self.render(self.current_only) if self.days else None)
        app.cal_filter = self.filter
        self.summary = app.label("", color=CAL["text"], font_size="15sp")
        self.summary.bold = True
        app.day_summary = self.summary
        self.fab = CalendarIcon("add", 56, pos_hint={"right": .98, "y": .025})
        self.fab.bind(on_release=lambda *_: self.choose_new(self.day))
        self.add_widget(self.fab)
        self.tint = calendar_background(self, CAL["bg"])
        self.theme_inputs()

    def label(self, text, **kwargs):
        kwargs.setdefault("color", CAL["text"])
        return self.app.label(text, **kwargs)

    def theme_inputs(self):
        self.filter.background_normal = self.filter.background_active = ""
        self.filter.background_color = CAL["card"]
        self.filter.foreground_color = self.summary.color = CAL["text"]
        self.filter.hint_text_color = CAL["muted"]

    def toggle_theme(self, modal=None):
        if modal:
            modal.dismiss()
        CAL.update(CALENDAR_THEMES["light" if CAL == CALENDAR_THEMES["dark"] else "dark"])
        self.tint.rgba = CAL["bg"]
        self.theme_inputs()
        self.fab.draw()
        self.render()

    @property
    def day(self):
        return self.app.calendar_day

    def stop(self, *_):
        if self.timer:
            self.timer.cancel()
            self.timer = None

    def tick(self, *_):
        if self.timeline:
            if self.rendered_today != date.today():
                self.render()
            else:
                self.timeline.now(datetime.now())

    def navigate(self, step):
        if not step:
            target = date.today()
        elif self.weekly:
            target = self.day + timedelta(days=step*7)
        else:
            target = self.shift(self.day, step)
        self.select(target)

    def select(self, day):
        if not 2 <= day.year <= 9998:
            return
        previous = self.day
        self.app.calendar_day = day
        if not self.weekly and day in self.days and (previous.year, previous.month) == (day.year, day.month):
            self.app.day_buttons[previous].set_selected(False)
            self.app.day_buttons[day].set_selected(True)
            self.details()
        else:
            self.render()

    def switch(self, weekly):
        if self.weekly != weekly:
            self.weekly = weekly
            self.render()

    def refresh(self):
        self.cache.clear()
        self.render()

    def render(self, current_only=False):
        self.rendered_today = date.today()
        self.current_only = current_only
        if self.summary.parent:
            self.summary.parent.remove_widget(self.summary)
        offset = self.scroll.scroll_y if self.timeline else None
        self.stop()
        self.timeline = None
        dates = visible_dates(self.day, self.weekly)
        months = {(d.year, d.month) for d in dates}
        if current_only:
            months = {(self.day.year, self.day.month)}
        self.body.clear_widgets()
        self.header(dates)
        try:
            self.cache = {m: self.cache[m] if m in self.cache else self.app.db.get_month_records(*m)
                          for m in sorted(months)}
            templates = self.app.templates.get("weekly_templates", []) if self.plans else ()
            rows = (r for batch in self.cache.values() for r in batch)
            self.days = agenda(dates, rows if self.kind != "日程" else (),
                               templates if self.kind == "全部" else (), self.filter.text.strip())
            if self.kind != "课程":
                for event in self.app.db.events_between(dates[0], dates[-1]):
                    for part in segments(event, dates[0], dates[-1]):
                        self.days[date.fromisoformat(part["日期"])].append(part)
                for items in self.days.values():
                    items.sort(key=lambda r: (not r.get("_event", {}).get("all_day"), minutes(r["开始时间"])))
        except (ValueError, TypeError, KeyError, OSError, DatabaseError) as exc:
            self.days = {}
            self.body.add_widget(self.label(f"无法读取课表：{exc}"))
            return
        self.scroll = CalendarScroll(self.navigate, self.tap)
        if self.filter.text.strip() or self.kind != "全部":
            caption = self.kind + (" · 教师 " + self.filter.text.strip()[:6] if self.filter.text else "")
            self.body.add_widget(action(caption + "   清除筛选", self.clear_filters, True, 12,
                                        size_hint_y=None, height=dp(36)))
        if self.weekly:
            self.week(dates, offset)
        else:
            self.month(dates)
        self.body.add_widget(self.scroll)

    def header(self, dates):
        bar = strip(56)
        prev, nxt = CalendarIcon("previous"), CalendarIcon("next")
        for icon, step in ((prev, -1), (nxt, 1)):
            icon.pos_hint = {"center_y": .5}
            icon.bind(on_release=lambda _, n=step: self.navigate(n))
        title = self.day.strftime("%Y年%m月")
        if self.weekly:
            title = f"{dates[0]:%m/%d} — {dates[-1]:%m/%d}"
        bar.add_widget(prev)
        bar.add_widget(action(title, self.jump, size=16 if self.weekly else 21))
        bar.add_widget(nxt)
        bar.add_widget(action("今", lambda: self.navigate(0), True, size_hint_x=None, width=dp(44)))
        self.body.add_widget(bar)
        modes = strip()
        modes.add_widget(action("月", lambda: self.switch(False), not self.weekly))
        modes.add_widget(action("周", lambda: self.switch(True), self.weekly))
        modes.add_widget(action("计划开" if self.plans else "计划关", self.toggle_plans, self.plans, 13))
        modes.add_widget(action("复制上周", self.copy_dialog, size=12))
        icon = CalendarIcon("filter")
        if self.filter.text:
            calendar_background(icon, CAL["selected"])
        icon.bind(on_release=lambda *_: self.filters())
        modes.add_widget(icon)
        self.body.add_widget(modes)

    def toggle_plans(self):
        self.plans = not self.plans
        self.render()

    def month(self, dates):
        head = GridLayout(cols=7, size_hint_y=None, height=dp(40))
        for i, name in enumerate(WEEK):
            head.add_widget(Label(text=name, font_name=FONT, font_size="13sp",
                                  color=CAL["muted" if i >= 5 else "text"]))
        self.body.add_widget(head)
        content = self.app.column(dp(8))
        content.padding = [0, 0, 0, dp(80)]
        grid = GridLayout(cols=7, size_hint_y=None, height=dp(60*6))
        calendar_background(grid, CAL["card"])
        self.app.day_buttons = {}
        for day in dates:
            tile = DateTile(day, day == date.today(), day.month != self.day.month,
                            day in self.app.holidays, self.days[day])
            tile.set_selected(day == self.day)
            tile.bind(on_release=lambda _, d=day: self.select(d))
            self.app.day_buttons[day] = tile
            grid.add_widget(tile)
        content.add_widget(grid)
        self.detail_box = self.app.column()
        content.add_widget(self.detail_box)
        self.details()
        self.scroll.add_widget(content)

    def details(self):
        self.detail_box.clear_widgets()
        rows = self.days[self.day]
        courses = [r for r in rows if "_plan" not in r and "_event" not in r]
        events = sum("_event" in r for r in rows)
        plans = sum("_plan" in r for r in rows)
        values = [self.hours(r) for r in courses]
        total = "课时待核对" if None in values else f"{sum(values):g} 课时"
        self.summary.text = f"{self.day:%m月%d日}  周{WEEK[self.day.weekday()]}   ·   {len(courses)} 节   {total}"
        self.summary.text += f"   ·   {events} 项日程"
        if plans:
            self.summary.text += f"   ·   {plans} 项计划"
        self.detail_box.add_widget(self.summary)
        self.cards = {}
        if not rows:
            self.detail_box.add_widget(self.label("暂无匹配课程" if self.filter.text else "这一天还没有安排课程。"))
        for row in rows:
            card = self.card(row)
            self.cards[card] = row
            self.detail_box.add_widget(card)

    def card(self, row):
        if "_event" in row:
            event = row["_event"]
            card = self.app.detail_card(CAL["card"])
            line = strip(28)
            swatch = Label(text="", font_name=FONT, size_hint_x=None, width=dp(6))
            calendar_background(swatch, event_color(event), 3)
            line.add_widget(swatch)
            when = "全天" if event["all_day"] else f"{row['开始时间']} – {row['结束时间']}"
            line.add_widget(Label(text=f"{when}    日程 · {CATEGORIES[event['category']]}",
                                  font_name=FONT, font_size="13sp", color=CAL["muted"]))
            card.add_widget(line)
            card.add_widget(self.label(event["title"], font_size="16sp"))
            return card
        plan = "_plan" in row
        card = self.app.detail_card(CAL["selected" if plan else "card"])
        tag = "计划 · " if plan else ""
        card.add_widget(self.label(
            f"{row['开始时间']} – {row['结束时间']}    {tag}{row['学科']}",
            color=CAL["plan" if plan else "ink"], font_size="15sp"))
        card.add_widget(self.label(
            f"{row['学生姓名']}    {row.get('地点') or ''}    {row.get('任课老师') or ''}",
            color=CAL["muted"], font_size="13sp"))
        return card

    def week(self, dates, offset):
        for holidays in (False, True):
            line = GridLayout(cols=8, size_hint_y=None, height=dp(40 if holidays else 56))
            line.add_widget(Label(text="全天" if holidays else "", font_name=FONT, font_size="11sp",
                                  color=CAL["muted"], size_hint_x=None, width=WeekTimeline.gutter))
            for d in dates:
                if holidays:
                    count = sum(bool(r.get("_event", {}).get("all_day")) for r in self.days[d])
                    caption = ("休" if d in self.app.holidays else "") + (f"·{count}" if count else "")
                    cell = action(caption, lambda day=d: self.day_sheet(day), bool(count), 11)
                    if d in self.app.holidays:
                        cell.color = CAL["danger"]
                    line.add_widget(cell)
                else:
                    cell = action(f"{WEEK[d.weekday()]}\n{d.day}", lambda day=d: self.day_sheet(day),
                                  d == self.day, 13, halign="center")
                    if d == date.today():
                        calendar_background(cell, CAL["primary"])
                        cell.color = CAL["card"]
                    line.add_widget(cell)
            self.body.add_widget(line)
        timed = {d: [r for r in rows if not r.get("_event", {}).get("all_day")]
                 for d, rows in self.days.items()}
        self.timeline = WeekTimeline(timed, self.day)
        self.scroll.add_widget(self.timeline)
        self.timer = Clock.schedule_interval(self.tick, 60)
        scroll = self.scroll

        def position(_):
            if self.scroll is scroll and self.timeline:
                first = min((minutes(r["开始时间"]) for r in timed[self.day]), default=450)
                start = min(450, max(0, first-15))
                span = max(1, self.timeline.height-scroll.height)
                scroll.scroll_y = offset if offset is not None else max(0, 1-start*self.timeline.hour/60/span)
        Clock.schedule_once(position, 0)

    def tap(self, x, y):
        if self.weekly:
            hit = self.timeline.hit(x, y)
            if hit:
                day, start, rows = hit
                if rows:
                    self.open_row(rows[0])
                else:
                    self.choose_new(day, start)
            return
        for tile in self.app.day_buttons.values():
            if tile.collide_point(x, y):
                tile.dispatch("on_release")
                return
        for card, row in self.cards.items():
            if card.collide_point(x, y):
                self.open_row(row)
                return

    def sheet(self, title):
        modal = ModalView(size_hint=(.94, .68), background_color=(0, 0, 0, 0))
        panel = BoxLayout(orientation="vertical", padding=dp(16), spacing=dp(8))
        calendar_background(panel, CAL["bg"], 24)
        bar = strip()
        bar.add_widget(self.label(title, font_size="16sp"))
        bar.add_widget(action("关闭", modal.dismiss, size_hint_x=None, width=dp(60)))
        panel.add_widget(bar)
        scroll = ScrollView(do_scroll_x=False)
        box = self.app.column()
        scroll.add_widget(box)
        panel.add_widget(scroll)
        modal.add_widget(panel)
        modal.open()
        return modal, box

    def day_sheet(self, day):
        self.select(day)
        modal, box = self.sheet(f"{day:%m月%d日}  周{WEEK[day.weekday()]}")
        for row in self.days[day]:
            box.add_widget(self.card(row))
            box.add_widget(self.app.button("查看详情", lambda r=row: self.open_row(r, modal), 44, "soft"))
        box.add_widget(self.app.button("新建事项", lambda: self.choose_new(day, previous=modal)))

    def create(self, modal, day, **kwargs):
        modal.dismiss()
        self.app.calendar_create(day, **kwargs)

    def open_row(self, row, previous=None):
        if previous:
            previous.dismiss()
        day = date.fromisoformat(row["日期"][:10])
        modal, box = self.sheet(f"{day:%Y年%m月%d日}")
        box.add_widget(self.card(row))
        if "_event" in row:
            event = row["_event"]
            start, end = (datetime.fromisoformat(event[k]) for k in ("start_at", "end_at"))
            span = (f"{start:%Y-%m-%d} 至 {end-timedelta(days=1):%Y-%m-%d} 全天" if event["all_day"]
                    else f"{start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M}")
            box.add_widget(self.label(span))
            rule = parse_rule(event["recurrence_rule"])
            if rule:
                freq = FREQUENCIES[rule["freq"]][-1]
                box.add_widget(self.label(f"每 {rule.get('interval', 1)} {freq}重复 · " +
                                          (event["recurrence_until"] or "长期")))
            advance = event["reminder_minutes"]
            if advance is not None:
                box.add_widget(self.label(f"提前 {advance} 分钟提醒" if advance else "开始时提醒"))
            box.add_widget(self.label(event["description"] or "暂无描述"))
            box.add_widget(self.app.button("编辑日程", lambda: self.editor(start.date(), event=event, previous=modal)))
            box.add_widget(self.app.button("删除日程", lambda: self.confirm_delete(event, modal), 46, "red"))
        elif "_plan" in row:
            box.add_widget(self.label("每周计划 · 录入保存后才计入课时"))
            box.add_widget(self.app.button("带入录入", lambda: self.create(modal, day, template=row["_plan"])))
        else:
            box.add_widget(self.label(f"{row.get('年级') or ''}    总课时 {self.hours(row)}"))
            box.add_widget(self.app.button("编辑课程", lambda: self.create(modal, day, edit=row)))

            def delete():
                modal.dismiss()
                self.app.delete_record(row["id"])
            box.add_widget(self.app.button("删除课程", delete, 46, "red"))
        return modal

    def jump(self):
        modal, box = self.sheet("跳转年月")
        year = TextInput(text=str(self.day.year), font_name=FONT, input_filter="int",
                         multiline=False, size_hint_y=None, height=dp(44))
        box.add_widget(year)

        def choose(m):
            if len(year.text) <= 4 and 2 <= int(year.text or 0) <= 9998:
                modal.dismiss()
                self.select(date(int(year.text), m, 1))
            else:
                self.app.notice("年份无效", "请输入 2 至 9998 的年份。")
        grid = GridLayout(cols=3, spacing=dp(6), size_hint_y=None, height=dp(214))
        for month in range(1, 13):
            grid.add_widget(action(f"{month}月", lambda m=month: choose(m), month == self.day.month))
        box.add_widget(grid)

    def filters(self):
        modal, box = self.sheet("日历筛选")
        target = "浅色" if CAL == CALENDAR_THEMES["dark"] else "深色"
        box.add_widget(action("切换为" + target + "日历", lambda: self.toggle_theme(modal), True))
        kinds = strip()
        for name in ("全部", "课程", "日程"):
            kinds.add_widget(action(name, lambda k=name: self.set_kind(k, modal), self.kind == name))
        box.add_widget(kinds)
        box.add_widget(self.label("教师筛选仅作用于课程和模板。"))
        if self.filter.parent:
            self.filter.parent.remove_widget(self.filter)
        box.add_widget(self.filter)
        box.add_widget(self.app.button("查看课表", modal.dismiss))
        box.add_widget(self.app.button("清除筛选", self.clear_filters, 44, "soft"))

    def copy_dialog(self):
        modal, box = self.sheet("复制上一周课表")
        target = self.app.week_target
        if target.parent:
            target.parent.remove_widget(target)
        target.input.text = self.day.isoformat()
        box.add_widget(target)
        box.add_widget(self.label("将目标周的上一周全部正式课程复制到目标周。不会复制模板，重复操作可能产生重复课程。"))

        def copy():
            modal.dismiss()
            self.app.calendar_day = date.fromisoformat(target.text)
            self.app.copy_previous_week()
        box.add_widget(self.app.button("确认复制", copy))

    def clear_filters(self):
        self.kind = "全部"
        self.filter.text = ""
        self.render()

    def set_kind(self, kind, modal):
        modal.dismiss()
        self.kind = kind
        self.render()

    def choose_new(self, day, start=None, previous=None):
        if previous:
            previous.dismiss()
        when = "" if start is None else f"  {start//60:02}:{start%60:02}"
        modal, box = self.sheet(f"{day:%m月%d日}{when}")

        def course():
            modal.dismiss()
            self.app.calendar_create(day, start)

        self.course_choice = self.app.button("正式课程 · 计入课时工资", course)
        box.add_widget(self.course_choice)
        box.add_widget(self.app.button("个人日程 · 不计入工资",
                                       lambda: self.editor(day, start, previous=modal), 48, "soft"))
        return modal

    def scope_sheet(self, event, previous, delete=False):
        if previous:
            previous.dismiss()
        modal, box = self.sheet("删除范围" if delete else "编辑范围")
        box.add_widget(self.label("按原计划时间确定范围。修改系列起点或频率会重置对应的例外。"))

        def choose(scope):
            if delete:
                return self.confirm_delete(event, modal, scope)
            return self.editor(self.day, event=event, previous=modal, scope=scope)
        for key, title in (("one", "仅本次"), ("future", "本次及以后"), ("all", "整个系列")):
            box.add_widget(action(title, lambda k=key: choose(k)))
        return modal

    def update_reminders(self, ask=False):
        reminders = getattr(self.app, "reminders", None)
        if reminders:
            reminders.refresh(ask=ask)

    def confirm_delete(self, event, previous, scope=None):
        if "_original" in event and not scope:
            return self.scope_sheet(event, previous, True)
        previous.dismiss()
        caption = {"one":"仅本次", "future":"本次及以后", "all":"整个系列"}
        modal, box = self.sheet("确认删除" + caption.get(scope, "日程"))
        box.add_widget(self.label(f"确定删除「{event['title']}」及其全部跨天片段？"))

        def remove():
            try:
                if scope:
                    self.app.db.change_occurrence(event["id"], event["_original"], scope)
                else:
                    self.app.db.delete_event(event["id"])
                self.update_reminders()
            except (ValueError, DatabaseError) as exc:
                self.app.notice("删除失败", str(exc))
                return
            modal.dismiss()
            self.refresh()
        box.add_widget(self.app.button("取消", modal.dismiss, 46, "soft"))
        box.add_widget(self.app.button("确认删除", remove, 46, "red"))
        return modal

    def editor(self, day, start=None, event=None, previous=None, scope=None):
        original = (event or {}).get("_original")
        if original and not scope:
            return self.scope_sheet(event, previous)
        if scope == "all":
            event = self.app.db.series(event["id"])
        if previous:
            previous.dismiss()
        modal, box = self.sheet("编辑日程" if event else "新建个人日程")
        modal.size_hint_y = .91
        initial = event or {}
        begin = datetime.combine(day, datetime.min.time()) + timedelta(minutes=540 if start is None else start)
        finish = begin + timedelta(hours=1)
        all_day = bool(initial.get("all_day"))
        if event:
            begin = datetime.fromisoformat(event["start_at"])
            finish = datetime.fromisoformat(event["end_at"]) - timedelta(days=int(all_day))

        def field(text, hint, multi=False):
            return TextInput(text=text, hint_text=hint, font_name=FONT, font_size="14sp",
                             background_normal="", background_active="", background_color=CAL["card"],
                             hint_text_color=CAL["muted"], foreground_color=CAL["text"],
                             padding=(dp(8), dp(10)), multiline=multi, size_hint_y=None,
                             height=dp(70 if multi else 44))

        title = field(initial.get("title", ""), "日程标题（必填）")
        box.add_widget(title)
        toggle = strip()
        box.add_widget(toggle)
        times = []
        for caption, instant in (("开始", begin), ("结束（全天包含当日）", finish)):
            box.add_widget(self.label(caption, color=CAL["muted"], font_size="12sp"))
            line = strip()
            d = field(instant.date().isoformat(), "YYYY-MM-DD")
            t = field(instant.strftime("%H:%M"), "HH:MM")
            t.size_hint_x = .62
            times.append((d, t))
            line.add_widget(d)
            line.add_widget(t)
            box.add_widget(line)

        def set_day(value):
            nonlocal all_day
            all_day = value
            toggle.clear_widgets()
            for yes, text in ((False, "指定时间"), (True, "全天")):
                toggle.add_widget(action(text, lambda v=yes: set_day(v), yes == all_day))
            for _, t in times:
                t.disabled = value
                t.opacity = .35 if value else 1
        set_day(all_day)

        category = initial.get("category", "personal")
        choices = GridLayout(cols=3, spacing=dp(4), size_hint_y=None, height=dp(92))
        box.add_widget(choices)

        def select(key):
            nonlocal category
            category = key
            choices.clear_widgets()
            for code, caption in CATEGORIES.items():
                btn = action(caption, lambda k=code: select(k), code == key, 13)
                if code == key:
                    calendar_background(btn, event_color(dict(category=code, color=None)), 16)
                    btn.color = (0,0,0,1) if code == "life" else (1,1,1,1)
                choices.add_widget(btn)
        select(category)
        color = field(initial.get("color") or "", "自定义颜色 #RRGGBB（选填）")
        description = field(initial.get("description", ""), "描述（选填）", True)
        box.add_widget(color)
        box.add_widget(description)
        rule = parse_rule(initial.get("recurrence_rule"))
        freq = rule.get("freq")
        interval = field(str(rule.get("interval", 1)), "间隔")
        days = field(",".join(str(d+1) for d in rule.get("days", [])), "星期 1,3,5（留空跟随开始日）")
        until = field(initial.get("recurrence_until") or "", "截止 YYYY-MM-DD（可留空）")
        if scope != "one":
            box.add_widget(self.label("重复 · 可自定义间隔", font_size="13sp"))
            options = strip()
            box.add_widget(options)
            extra = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4))
            extra.bind(minimum_height=extra.setter("height"))
            box.add_widget(extra)

            def frequency(value):
                nonlocal freq
                freq = value
                options.clear_widgets()
                extra.clear_widgets()
                for key, name in [(None, "无"), *FREQUENCIES.items()]:
                    options.add_widget(action(name, lambda k=key: frequency(k), key == freq, 12))
                if freq:
                    extra.add_widget(self.label("间隔单位为" + FREQUENCIES[freq][-1] + "，可填 1 至 999", font_size="12sp"))
                    extra.add_widget(interval)
                    if freq == "weekly":
                        extra.add_widget(days)
                    extra.add_widget(until)
            frequency(freq)

        advance = initial.get("reminder_minutes")
        reminder = field("" if advance is None else str(advance), "提前分钟数（留空关闭，0 为开始时）")
        box.add_widget(self.label("提醒 · 提前分钟数", font_size="13sp"))
        presets = GridLayout(cols=4, size_hint_y=None, height=dp(92), spacing=dp(4))
        for value in ("", "0", "5", "10", "15", "30", "60"):
            presets.add_widget(action({"":"关闭", "0":"开始时"}.get(value, value),
                                      lambda v=value: setattr(reminder, "text", v), size=12))
        box.add_widget(presets)
        box.add_widget(reminder)
        service = getattr(self.app, "reminders", None)
        if service:
            box.add_widget(self.label(service.status, color=CAL["muted"], font_size="12sp"))
        error = self.label("", color=CAL["danger"], font_size="12sp")
        error.height = 0
        modal.children[0].add_widget(error)

        def save():
            try:
                values = []
                for i, (d, t) in enumerate(times):
                    stamp = datetime.strptime(d.text.strip() + " " + ("00:00" if all_day else t.text.strip()),
                                              "%Y-%m-%d %H:%M")
                    values.append((stamp + timedelta(days=i if all_day else 0)).isoformat(timespec="minutes"))
                data = dict(title=title.text.strip(), description=description.text,
                            start_at=values[0], end_at=values[1], category=category,
                            color=color.text.strip() or None, all_day=int(all_day),
                            reminder_minutes=int(reminder.text) if reminder.text.strip() else None)
                if scope != "one":
                    repeat = None
                    if freq:
                        repeat = dict(freq=freq, interval=int(interval.text))
                        if freq == "weekly" and days.text.strip():
                            repeat["days"] = sorted({int(d)-1 for d in days.text.replace("，", ",").split(",")})
                    data.update(recurrence_rule=json.dumps(repeat) if repeat else None,
                                recurrence_until=(until.text.strip() or None) if repeat else None)
                if scope:
                    self.app.db.change_occurrence(initial["id"], original, scope, data)
                else:
                    self.app.db.save_event(data, initial.get("id"))
                self.update_reminders(data["reminder_minutes"] is not None)
            except (ValueError, TypeError, OverflowError, DatabaseError) as exc:
                error.text = "请核对日期、时间或日程内容。" if "time data" in str(exc) else str(exc)
                return
            modal.dismiss()
            self.app.calendar_day = date.fromisoformat(values[0][:10])
            if self.kind == "课程":
                self.kind = "全部"
            self.refresh()
        modal.children[0].add_widget(self.app.button("保存日程", save))
        return modal
