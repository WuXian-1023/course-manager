
# -*- coding: utf-8 -*-

import json
import os
import tempfile
from pathlib import Path
import ssl
import http.client

from datetime import date, timedelta
from urllib.parse import urlsplit

from .schema import TOOLS
from .prompts import SYSTEM_PROMPT
from .memory import ConversationMemory

from .data import (
    CourseDatabase,
    NoCoursesError,
    get_month_income,
)

from .course import (
    get_day_courses,
    get_month_courses,
    get_all_courses,
    get_course_database_stats,
)

from .analytics import get_month_course_analytics

from .overtime import (
    get_day_overtime,
    get_month_overtime,
)

from .student import (
    get_student_stats,
    get_month_student_ranking,
    get_month_student_income_ranking,
)


FUNCTIONS = {
    function.__name__: function
    for function in (
        get_day_courses,
        get_month_courses,
        get_all_courses,
        get_course_database_stats,
        get_month_income,
        get_month_overtime,
        get_day_overtime,
        get_student_stats,
        get_month_student_ranking,
        get_month_student_income_ranking,
        get_month_course_analytics,
    )
}


SCHEMAS = {
    tool["function"]["name"]: tool["function"]["parameters"]
    for tool in TOOLS
}


VIEWS = {
    "当日课程": "get_day_courses",
    "月份课程": "get_month_courses",
    "全部课程": "get_all_courses",
    "数据库统计": "get_course_database_stats",
    "月份工资": "get_month_income",
    "月份加班": "get_month_overtime",
    "当日加班": "get_day_overtime",
    "学生详情": "get_student_stats",
    "学生课程排名": "get_month_student_ranking",
    "学生收入排名": "get_month_student_income_ranking",
    "按年级": "get_month_course_analytics",
    "按学科": "get_month_course_analytics",
    "按地点": "get_month_course_analytics",
    "按任课老师": "get_month_course_analytics",
}


class AssistantError(Exception):
    pass


def validate_arguments(name, arguments):

    if name not in FUNCTIONS:
        raise AssistantError("不支持该工具。")

    if not isinstance(arguments, dict):
        raise AssistantError("工具参数格式错误。")

    schema = SCHEMAS[name]
    properties = schema.get("properties", {})

    if set(arguments) - set(properties):
        raise AssistantError("存在不允许使用的工具参数。")

    if set(schema.get("required", [])) - set(arguments):
        raise AssistantError("工具缺少必要参数。")

    for key, value in arguments.items():

        rule = properties[key]

        if rule.get("type") == "integer":
            if type(value) is not int:
                raise AssistantError("工具需要整数参数。")

        if rule.get("type") == "string":
            if not isinstance(value, str):
                raise AssistantError("工具需要文本参数。")

        if "enum" in rule and value not in rule["enum"]:
            raise AssistantError("统计维度不合法。")

    if "year" in arguments:
        if not 1 <= arguments["year"] <= 9999:
            raise AssistantError("年份不合法。")

    if "month" in arguments:
        if not 1 <= arguments["month"] <= 12:
            raise AssistantError("月份不合法。")

    if "day" in arguments:

        try:
            value = date.fromisoformat(arguments["day"])

            if value.isoformat() != arguments["day"]:
                raise ValueError()

        except ValueError:
            raise AssistantError("日期应使用 YYYY-MM-DD。")


def execute_tool(database, name, arguments):

    validate_arguments(name, arguments)

    function = FUNCTIONS[name]

    return function(
        **arguments,
        database=database
    )


# 允许发送给模型的统计字段。
# 原始课程记录、学生名单及数据库路径不发送。
SAFE_NUMBERS = {
    "课程数量",
    "课程总数",
    "加班课程数",
    "总课时",
    "课时工资",
    "学生数量",
    "加班课程数量",
    "额外折算课时",
    "加班额外折算课时",
    "加班额外收入",
    "课时费合计",
    "课时费核对差额",
    "学生课时费合计",
    "原 App 课时费",
    "分类数量",
    "本次返回数量",
    "找到学生",
}


def make_summary(name, result):

    if name == "get_month_income":

        summary = {
            key: value
            for key, value in result["summary"].items()
            if type(value) in (int, float)
        }

        summary["课程数量"] = len(result["rows"])

        summary["总课时"] = round(
            sum(
                float(row.get("总课时") or 0)
                for row in result["rows"]
            ),
            2
        )

        return summary

    return {
        key: value
        for key, value in result.items()
        if key in SAFE_NUMBERS
        and type(value) in (int, float, bool)
    }


def format_value(key, value):

    if isinstance(value, bool):
        return "是" if value else "否"

    money_words = (
        "工资", "课时费", "信息费",
        "补贴", "收入", "全勤", "晚托"
    )

    if any(word in key for word in money_words):
        return f"{float(value):,.2f} 元"

    return str(value)


def format_result(name, arguments, result):

    if "day" in arguments:
        period = arguments["day"]

    elif "year" in arguments:
        period = (
            f"{arguments['year']}年"
            f"{arguments['month']}月"
        )

    else:
        period = "全部记录"

    if "dimension" in arguments:
        title = "按" + arguments["dimension"] + "分析"
    else:
        title = next(
            (
                label
                for label, tool in VIEWS.items()
                if tool == name
            ),
            "查询结果"
        )

    lines = [
        f"【{title}】",
        period,
        "",
    ]

    if "student_name" in arguments:
        lines.append(
            "学生姓名：" + arguments["student_name"]
        )

    summary = make_summary(name, result)

    for key, value in summary.items():
        lines.append(
            f"{key}：{format_value(key, value)}"
        )

    if result.get("找到学生") is False:
        lines.append("该月份没有找到学生记录。")

    if name == "get_course_database_stats":
        lines.append("数据库模式：只读")

    if name == "get_month_income":

        lines.append("")
        lines.append("【校区收入】")

        for location, item in result["location_totals"].items():

            lines.append(
                f"{location}\n"
                f"课时费 {item['课时费']:.2f} 元，"
                f"信息费 {item['学生信息费']:.2f} 元，"
                f"合计 {item['校区合计']:.2f} 元"
            )

    detail_keys = (
        "课程列表",
        "课程明细",
        "加班明细",
        "排名",
        "分类统计",
    )

    for key in detail_keys:

        items = result.get(key, [])

        if not items:
            continue

        lines.append("")
        lines.append(f"【{key}】")

        for index, row in enumerate(items[:30], 1):

            if key == "分类统计":

                lines.append(
                    f"{index}. {row['分类']}\n"
                    f"{row['课程数量']}节  "
                    f"{row['总课时']}课时  "
                    f"{row['课时费']:.2f}元  "
                    f"{row['课时费占比']:.2f}%"
                )

            elif key == "排名":

                lines.append(
                    f"{index}. {row['学生姓名']}\n"
                    f"{row['课程数量']}节  "
                    f"{row['总课时']}课时  "
                    f"分摊课时费 {row['课时工资']:.2f}元"
                )

            elif key == "加班明细":

                lines.append(
                    f"{row['日期']}  "
                    f"{row['开始时间']}-{row['结束时间']}\n"
                    f"{row['学生姓名']}  "
                    f"增加 {row['额外加班收入']:.2f}元"
                )

            else:

                lines.append(
                    f"{row.get('日期', '')}  "
                    f"{row.get('开始时间', '')}-"
                    f"{row.get('结束时间', '')}\n"
                    f"{row.get('学生姓名', '')}  "
                    f"{row.get('学科', '')}  "
                    f"{row.get('年级', '')}  "
                    f"{row.get('地点', '')}"
                )

                if "分摊课时费" in row:
                    lines.append(
                        f"分摊课时费 "
                        f"{row['分摊课时费']:.2f}元"
                    )

        if len(items) > 30:
            lines.append(
                f"当前展示前30条，共{len(items)}条。"
            )

    if result.get("是否还有更多"):
        lines.append("还有更多课程，可通过课程记录页面查看。")

    return "\n".join(lines)


DEFAULT_URL = "https://gpt-api.cc/v1"
MODELS = (
    "claude-opus-4-5", "claude-opus-4-5-20251101", "deepseek-v3", "gemini-4-carbon",
    "gpt-4o", "gpt-5-codex-high", "gpt-5-codex-low", "gpt-5-codex-medium",
    "gpt-6-sol", "gpt-6.1-sol", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.3-astra",
)


def normalize_base(url):
    url = url.strip()
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.port == 0 or parsed.query or parsed.fragment
            or any(c.isspace() for c in url)):
        raise ValueError("请填写有效的 HTTPS 接口地址。")
    path = parsed.path.rstrip("/").removesuffix("/chat/completions").rstrip("/")
    while path.endswith("/v1/v1"):
        path = path[:-3]
    return parsed._replace(path=path).geturl()


def completion_url(url):
    return normalize_base(url) + "/chat/completions"


class ModelSettings:
    """独立于课程备份的应用私有配置。"""
    def __init__(self, path):
        self.path = Path(path)
        self.config = (DEFAULT_URL, MODELS[0], "")
        self.models = list(MODELS)
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("AI 配置格式错误")
            model = data.get("model") or MODELS[0]
            self.config = (normalize_base(data.get("base_url") or DEFAULT_URL),
                           model.strip(), data.get("api_key", "").strip())
            for name in [*data.get("custom_models", []), model]:
                if isinstance(name, str) and name.strip() and name.strip() not in self.models:
                    self.models.append(name.strip())

    def save(self, url, model, key):
        url, model, key = normalize_base(url), model.strip(), key.strip()
        if not model:
            raise ValueError("请输入模型名称")
        models = self.models if model in self.models else [*self.models, model]
        data = dict(base_url=url, model=model, api_key=key, custom_models=models[len(MODELS):])
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", encoding="utf-8",
                                         delete=False) as f:
            try:
                json.dump(data, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
                os.replace(f.name, self.path)
            finally:
                Path(f.name).unlink(missing_ok=True)
        self.models = models
        self.config = (url, model, key)


def request_model(config, messages):
    import certifi
    base_url, model, api_key = config
    try:
        parsed = urlsplit(completion_url(base_url))
    except ValueError as exc:
        raise AssistantError("请填写有效的 HTTPS 接口地址。") from exc
    if not model or not api_key:
        raise AssistantError("请先配置 API Key。")
    path = parsed.path

    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
        },
        ensure_ascii=False
    ).encode("utf-8")

    context = ssl.create_default_context(
        cafile=certifi.where()
    )

    conn = http.client.HTTPSConnection(
        parsed.hostname,
        parsed.port or 443,
        timeout=45,
        context=context
    )

    try:

        conn.request(
            "POST",
            path,
            body=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + api_key,
            }
        )

        response = conn.getresponse()

        if response.status != 200:

            raise AssistantError(
                f"模型接口请求失败，HTTP {response.status}。"
                "请检查接口、模型及配置。"
            )

        raw = response.read(2 * 1024 * 1024 + 1)

        if len(raw) > 2 * 1024 * 1024:
            raise AssistantError("模型响应过大。")

        data = json.loads(raw.decode("utf-8"))

        return data["choices"][0]["message"]

    finally:
        conn.close()


class CourseManagerAgent:

    def __init__(self, db_path):

        self.db_path = db_path

        self.memory = ConversationMemory(
            max_messages=30
        )

        self.config = None
        self.max_tool_rounds = 6

    def reset(self):

        self.memory.clear()

    def configure(self, base_url, model, api_key):

        self.config = (
            base_url.strip(),
            model.strip(),
            api_key.strip()
        )

        self.reset()

    def local_query(self, label, day, student_name=""):

        name = VIEWS[label]

        schema = SCHEMAS[name]

        required = schema.get("required", [])

        arguments = {}

        if "day" in required or "year" in required:

            selected = date.fromisoformat(day)

            if "day" in required:
                arguments["day"] = selected.isoformat()

            if "year" in required:
                arguments["year"] = selected.year
                arguments["month"] = selected.month

        if "student_name" in required:

            if not student_name.strip():
                raise AssistantError("请输入学生姓名。")

            arguments["student_name"] = student_name.strip()

        if "dimension" in required:
            arguments["dimension"] = label[1:]

        database = CourseDatabase(self.db_path)

        result = execute_tool(
            database,
            name,
            arguments
        )

        return format_result(
            name,
            arguments,
            result
        )

    def chat(self, question):

        if not self.config:
            raise AssistantError("请先配置 AI 服务。")

        today = date.today()

        prev = today.replace(day=1) - timedelta(days=1)

        next_month = (
            today.replace(day=28) + timedelta(days=4)
        )

        context = (
            f"\n当前日期 {today.isoformat()}。"
            f"\n本月 {today.year}年{today.month}月。"
            f"\n上个月 {prev.year}年{prev.month}月。"
            f"\n下个月 {next_month.year}年{next_month.month}月。"
            "\n课程明细、学生排名及分类名称由手机本地展示。"
            "\n工具只向模型返回统计摘要。"
            "\n不得编造未提供的学生姓名、课程明细或排名。"
            "\n没有查询到真实数据时不得声称已查询。"
        )

        messages = [{
            "role": "system",
            "content": SYSTEM_PROMPT + context,
        }]

        messages.extend(self.memory.get_messages())

        messages.append({
            "role": "user",
            "content": question,
        })

        cards = []
        database = None

        call_count = 0

        for round_index in range(self.max_tool_rounds + 1):

            message = request_model(
                self.config,
                messages
            )

            calls = message.get("tool_calls") or []

            if not calls:

                answer = (
                    message.get("content")
                    or "查询完成，请查看本机统计结果。"
                )

                self.memory.add_user(question)
                self.memory.add_assistant(answer)

                if cards:
                    return "\n\n".join(
                        cards + ["【AI 分析】\n" + answer]
                    )

                return "【AI 回复·本轮未查询本机数据】\n" + answer

            if round_index >= self.max_tool_rounds:
                break

            call_count += len(calls)

            if call_count > 12:
                break

            messages.append({
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": calls,
            })

            for call in calls:

                try:

                    name = call["function"]["name"]

                    arguments = json.loads(
                        call["function"]["arguments"]
                    )

                    validate_arguments(
                        name,
                        arguments
                    )

                    if database is None:
                        database = CourseDatabase(
                            self.db_path
                        )

                    result = execute_tool(
                        database,
                        name,
                        arguments
                    )

                    cards.append(
                        format_result(
                            name,
                            arguments,
                            result
                        )
                    )

                    tool_result = {
                        "success": True,
                        "data": make_summary(name, result),
                        "本机明细已展示": True,
                    }

                except NoCoursesError as exc:

                    cards.append(str(exc))

                    tool_result = {
                        "success": True,
                        "data": {
                            "课程数量": 0,
                            "提示": "该月份没有有效课程记录",
                        }
                    }

                except Exception:

                    tool_result = {
                        "success": False,
                        "message": "本机查询失败，请检查查询参数。",
                    }

                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(
                        tool_result,
                        ensure_ascii=False,
                        allow_nan=False
                    )
                })

        if cards:
            return "\n\n".join(
                cards + ["已达到工具调用次数限制。"]
            )

        return "工具调用次数过多，请缩小查询范围。"
