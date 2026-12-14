# -*- coding: utf-8 -*-
"""云端 AI 模型适配器。"""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from kivy.network.urlrequest import UrlRequest

from .base import AIProvider, AIConfigError, AIProviderError
from .config import AIConfig


class CloudProvider(AIProvider):
    provider_name = "cloud"
    status_message = "请配置云端后端地址和访问 Token。"

    def __init__(self, backend_url="", token=""):
        self.backend_url = ""
        self.token = ""
        self.configure(backend_url, token)

    @property
    def is_configured(self):
        return bool(self.backend_url and self.token)

    def configure(self, backend_url, token):
        """设置后端地址和运行期间使用的 Token。"""
        self.backend_url = AIConfig.validate_backend_url(
            backend_url
        )

        if not isinstance(token, str):
            raise AIConfigError("访问 Token 必须是文本。")

        self.token = token.strip()

    def _validate_request(self, prompt):
        if not isinstance(prompt, str) or not prompt.strip():
            raise AIConfigError("用户输入不能为空。")

        if not self.is_configured:
            raise AIConfigError(
                "请先配置云端后端地址和访问 Token。"
            )

        return prompt.strip()

    def _chat_url(self):
        return self.backend_url.rstrip("/") + "/chat"

    def _headers(self):
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": "Bearer " + self.token,
        }

    @staticmethod
    def _parse_response(data):
        if not isinstance(data, dict):
            raise AIProviderError("云端返回的数据格式无效。")

        reply = data.get("reply")
        if not isinstance(reply, str) or not reply.strip():
            raise AIProviderError("云端模型返回了空内容。")

        model = data.get("model", "unknown")
        if not isinstance(model, str):
            model = "unknown"

        return reply.strip(), model

    @staticmethod
    def _http_error_message(status):
        if status == 401:
            return "访问 Token 无效或已失效，请重新配置。"
        if status == 422:
            return "请求内容不符合后端接口要求。"
        if status >= 500:
            return "云端服务暂时不可用，请稍后重试。"
        return "云端请求失败，HTTP 状态码：{}".format(status)

    def generate(self, prompt, context=None, **options):
        """同步调用云端接口，保留兼容能力。"""
        prompt = self._validate_request(prompt)
        timeout = options.get("timeout", 30)

        body = json.dumps(
            {"message": prompt},
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self._chat_url(),
            data=body,
            headers=self._headers(),
            method="POST",
        )

        try:
            with urlopen(request, timeout=timeout) as response:
                data = json.loads(
                    response.read().decode("utf-8")
                )
                reply, model = self._parse_response(data)
                return {
                    "reply": reply,
                    "model": model,
                }

        except HTTPError as exc:
            raise AIProviderError(
                self._http_error_message(exc.code)
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise AIProviderError(
                "无法连接云端服务，请检查网络和后端地址。"
            ) from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AIProviderError(
                "云端返回了无法解析的数据。"
            ) from exc

    def generate_async(
        self,
        prompt,
        on_success,
        on_error,
        context=None,
        **options
    ):
        """通过 Kivy UrlRequest 异步调用云端接口。"""
        prompt = self._validate_request(prompt)

        if not callable(on_success) or not callable(on_error):
            raise AIConfigError("成功和失败回调必须是可调用对象。")

        timeout = options.get("timeout", 30)

        body = json.dumps(
            {"message": prompt},
            ensure_ascii=False,
        )

        def handle_success(request, result):
            try:
                reply, model = self._parse_response(result)
                on_success(reply, model)
            except AIProviderError as exc:
                on_error(exc)
            except Exception:
                on_error(
                    AIProviderError("处理云端响应时发生错误。")
                )

        def handle_failure(request, result):
            status = getattr(request, "resp_status", None)

            if status is None:
                status = getattr(request, "status", None)

            message = (
                self._http_error_message(status)
                if isinstance(status, int)
                else "云端请求失败。"
            )
            on_error(AIProviderError(message))

        def handle_error(request, error):
            on_error(
                AIProviderError(
                    "网络连接失败或请求超时，请检查网络后重试。"
                )
            )

        return UrlRequest(
            self._chat_url(),
            req_body=body,
            req_headers=self._headers(),
            method="POST",
            timeout=timeout,
            on_success=handle_success,
            on_failure=handle_failure,
            on_error=handle_error,
        )
