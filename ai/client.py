# -*- coding: utf-8 -*-
"""AI 统一调用入口，负责模型适配器选择和请求转发。"""

from .base import AIConfigError
from .cloud_provider import CloudProvider
from .local_provider import LocalProvider


class AIClient:
    """统一 AI 客户端。

    功能：
    1. 管理云端和本地模型适配器。
    2. 在切换模型时保留运行期间的配置。
    3. 提供同步和异步模型调用接口。
    4. 统一返回模型配置状态。

    Token 仅保存在当前客户端的运行内存中，
    不通过本客户端写入磁盘。
    """

    PROVIDERS = {
        "cloud": CloudProvider,
        "local": LocalProvider,
    }

    def __init__(self, provider="cloud"):
        """初始化 AI 客户端。"""

        # 每个 AIClient 独立管理自己的 Provider 实例。
        # 避免切换模型时重新创建已配置的适配器。
        self._providers = {}

        self.provider = None

        self.set_provider(provider)

    def _get_provider(self, provider):
        """获取指定适配器，首次使用时创建实例。"""

        provider = str(provider).strip().lower()

        provider_class = self.PROVIDERS.get(provider)

        if provider_class is None:
            supported = ", ".join(sorted(self.PROVIDERS))

            raise AIConfigError(
                "不支持的 AI Provider：{}。可选：{}".format(
                    provider, supported
                )
            )

        if provider not in self._providers:
            self._providers[provider] = provider_class()

        return self._providers[provider]

    def set_provider(self, provider):
        """切换云端或本地模型适配器。

        已经创建的适配器将被复用，
        避免模型切换过程中丢失配置。
        """

        self.provider = self._get_provider(provider)

        return self.provider.provider_name

    def configure_cloud(self, backend_url, token):
        """配置云端 AI 后端地址和运行期间使用的 Token。

        配置云端模型不会自动切换当前 Provider。

        先创建并验证新的云端适配器，
        验证成功后再替换原配置，
        避免无效配置破坏原有的可用配置。
        """

        cloud_provider = self.PROVIDERS["cloud"](
            backend_url=backend_url,
            token=token,
        )

        self._providers["cloud"] = cloud_provider

        # 当前正在使用云端模型时，
        # 同步更新当前适配器引用。
        if self.current_provider == "cloud":
            self.provider = cloud_provider

    @staticmethod
    def _validate_prompt(prompt):
        """检查并整理用户输入。"""

        if not isinstance(prompt, str) or not prompt.strip():
            raise AIConfigError("用户输入不能为空。")

        return prompt.strip()

    def generate(self, prompt, context=None, **options):
        """通过当前适配器同步生成回答。"""

        prompt = self._validate_prompt(prompt)

        return self.provider.generate(
            prompt,
            context=context,
            **options
        )

    def generate_async(
        self,
        prompt,
        on_success,
        on_error,
        context=None,
        **options
    ):
        """通过当前适配器异步生成回答。

        参数：
            prompt:
                用户输入。

            on_success:
                成功回调，格式为 on_success(reply, model)。

            on_error:
                失败回调，格式为 on_error(error)。

            context:
                可选上下文信息。

            **options:
                其他提供商参数，例如 timeout。

        返回：
            当前适配器创建的异步请求对象。
        """

        prompt = self._validate_prompt(prompt)

        if not callable(on_success) or not callable(on_error):
            raise AIConfigError(
                "成功和失败回调必须是可调用对象。"
            )

        # 本地模型目前仅预留接口。
        # 不直接调用基类中尚未实现的异步方法。
        if (
            self.current_provider == "local"
            and not self.provider.is_configured
        ):
            raise AIConfigError(
                self.provider.status_message
            )

        return self.provider.generate_async(
            prompt,
            on_success,
            on_error,
            context=context,
            **options
        )

    @property
    def current_provider(self):
        """返回当前使用的 Provider 名称。"""

        return self.provider.provider_name

    def get_status(self):
        """返回当前 AI Provider 状态，不执行网络请求。"""

        configured = bool(self.provider.is_configured)

        return {
            "provider": self.current_provider,
            "configured": configured,
            "available": configured,
            "message": (
                "AI 模型已配置，可以调用。"
                if configured
                else self.provider.status_message
            ),
        }
