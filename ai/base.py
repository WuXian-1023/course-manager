# -*- coding: utf-8 -*-
"""AI 模型统一接口定义。"""


class AIError(Exception):
    """AI 模块基础异常。"""


class AIConfigError(AIError):
    """AI 配置错误。"""


class AIProviderError(AIError):
    """AI 模型服务异常。"""


class AIProvider:
    """所有 AI 模型适配器的统一基类。"""

    provider_name = "base"

    def generate(self, prompt, context=None, **options):
        """同步生成回答。"""
        raise NotImplementedError(
            "AI Provider 必须实现 generate() 方法"
        )

    def generate_async(
        self,
        prompt,
        on_success,
        on_error,
        context=None,
        **options
    ):
        """
        异步生成回答。

        on_success(reply, model)：请求成功。
        on_error(error)：请求失败。
        """
        raise NotImplementedError(
            "AI Provider 必须实现 generate_async() 方法"
        )
