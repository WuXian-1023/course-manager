# -*- coding: utf-8 -*-
"""CourseManager AI 配置管理。"""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from .base import AIConfigError


class AIConfig:
    """管理 AI 后端地址，不保存访问 Token。"""

    def __init__(self, config_path):
        self.config_path = Path(config_path)

    @staticmethod
    def validate_backend_url(url):
        """检查后端地址格式。"""
        if not isinstance(url, str):
            raise AIConfigError("后端地址必须是文本。")

        url = url.strip()

        if not url:
            return ""

        if any(char.isspace() for char in url):
            raise AIConfigError("后端地址不能包含空格。")

        try:
            parsed = urlsplit(url)
            valid = (
                parsed.scheme in ("http", "https")
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
                and parsed.query == ""
                and parsed.fragment == ""
            )

            if parsed.port is not None:
                valid = valid and 1 <= parsed.port <= 65535

        except ValueError:
            valid = False

        if not valid:
            raise AIConfigError(
                "后端地址格式无效，请填写完整的 HTTP 或 HTTPS 地址。"
            )

        return url.rstrip("/")

    def load(self):
        """读取后端地址；文件不存在时返回空地址。"""
        if not self.config_path.exists():
            return {"backend_url": ""}

        try:
            data = json.loads(
                self.config_path.read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError) as exc:
            raise AIConfigError("AI 配置文件读取失败。") from exc

        if not isinstance(data, dict):
            raise AIConfigError("AI 配置文件格式无效。")

        return {
            "backend_url": self.validate_backend_url(
                data.get("backend_url", "")
            )
        }

    def save(self, backend_url):
        """只保存后端地址，不保存任何 Token。"""
        backend_url = self.validate_backend_url(backend_url)

        try:
            self.config_path.parent.mkdir(
                parents=True,
                exist_ok=True,
                mode=0o700,
            )
            os.chmod(self.config_path.parent, 0o700)

            self.config_path.write_text(
                json.dumps(
                    {"backend_url": backend_url},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            os.chmod(self.config_path, 0o600)

        except OSError as exc:
            raise AIConfigError("AI 配置文件保存失败。") from exc

        return backend_url
