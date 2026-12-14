# -*- coding: utf-8 -*-
"""CourseManager AI 接口模块。"""

from .base import (
    AIError,
    AIConfigError,
    AIProviderError,
    AIProvider,
)
from .client import AIClient

__all__ = [
    "AIError",
    "AIConfigError",
    "AIProviderError",
    "AIProvider",
    "AIClient",
]
