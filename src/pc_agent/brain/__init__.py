"""Brain package boundary (M3a).

Holds local conversation storage. Must not import PySide6, ``pc_agent.ui``,
``pc_agent.providers`` or any credential code, so that it can later move to a
separate process without change.
"""

from pc_agent.brain.history import (
    Conversation,
    ConversationNotFoundError,
    ConversationStore,
    ConversationSummary,
    ConversationTooLargeError,
    ConversationUnreadableError,
    Message,
    StoreError,
    StoreWriteError,
    default_conversations_root,
)

__all__ = [
    "Conversation",
    "ConversationNotFoundError",
    "ConversationStore",
    "ConversationSummary",
    "ConversationTooLargeError",
    "ConversationUnreadableError",
    "Message",
    "StoreError",
    "StoreWriteError",
    "default_conversations_root",
]
