# -*- coding: utf-8 -*-

class ConversationMemory:
    """简单的多轮对话记忆。"""

    def __init__(self, max_messages=30):
        self.max_messages = max_messages
        self.messages = []

    def add_user(self, content):
        self.messages.append({
            "role": "user",
            "content": content,
        })
        self._trim()

    def add_assistant(self, content):
        self.messages.append({
            "role": "assistant",
            "content": content,
        })
        self._trim()

    def _trim(self):
        """只保留最近的对话消息。"""

        if len(self.messages) > self.max_messages:
            self.messages = self.messages[-self.max_messages:]

    def clear(self):
        """清空当前对话。"""

        self.messages.clear()

    def get_messages(self):
        return list(self.messages)
