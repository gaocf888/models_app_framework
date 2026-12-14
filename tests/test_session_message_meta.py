"""历史消息 meta.intent_label 落库与模型映射。"""

from __future__ import annotations

from app.conversation.manager import ConversationManager
from app.conversation.store import ConversationStore
from app.models.chatbot import SessionMessageItem, SessionMessageMeta


def test_append_assistant_message_persists_meta_intent_label(monkeypatch):
    monkeypatch.setattr(
        "app.conversation.manager.get_archive_store",
        lambda: type("A", (), {"enabled": False, "fallback_enabled": False})(),
    )
    mgr = ConversationManager(store=ConversationStore())
    mgr.append_assistant_message(
        "u_meta",
        "s_meta",
        "查数结果",
        meta={"intent_label": "data_query"},
    )
    msgs = mgr.get_session_messages("u_meta", "s_meta")
    assert len(msgs) == 1
    assert msgs[0]["meta"] == {"intent_label": "data_query"}


def test_session_message_item_meta_model():
    item = SessionMessageItem(
        message_id="a" * 64,
        role="assistant",
        content="ok",
        meta=SessionMessageMeta(intent_label="data_query"),
    )
    dumped = item.model_dump()
    assert dumped["meta"]["intent_label"] == "data_query"

    empty = SessionMessageItem(message_id="b" * 64, role="assistant", content="old")
    assert empty.meta is None
