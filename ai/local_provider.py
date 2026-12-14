# -*- coding: utf-8 -*-
"""本地 AI 模型适配器预留。"""

from .base import AIProvider, AIConfigError


class LocalProvider(AIProvider):
    provider_name = "local"
    is_configured = False
    status_message = "本地 AI 模型尚未接入。"

    def generate(self, prompt, context=None, **options):
        """当前仅预留接口，不加载或运行本地模型。"""
        raise AIConfigError(
            "本地 AI 模型尚未接入。"
        )
