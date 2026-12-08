"""Integration checks for a dedicated Redis instance configured via REDIS_*."""

from uuid import uuid4

from maya_sawa.core.database.connection_pool import get_pool_manager
from maya_sawa.core.services.chat_history import ChatHistoryManager


def test_redis_connection():
    pool_manager = get_pool_manager()
    assert pool_manager.redis_pool is not None
    client = pool_manager.get_redis_connection()

    assert client.ping()
    key = f"test:maya_sawa:connection:{uuid4()}"
    try:
        assert client.set(key, "Hello Redis!", ex=60)
        assert client.get(key) == "Hello Redis!"
        assert pool_manager.get_pool_status()["redis"]["pool_initialized"]
    finally:
        client.delete(key)


def test_chat_history_manager():
    manager = ChatHistoryManager()
    user_id = f"test-{uuid4()}"
    message = "Hello, this is a test message"
    answer = "Hello! This is a test response"

    try:
        assert manager.save_conversation(user_message=message, ai_answer=answer, user_id=user_id)
        history = manager.get_conversation_history(user_id)
        assert len(history) == 1
        assert history[0]["user_message"] == message
        assert history[0]["ai_answer"] == answer
    finally:
        manager.clear_conversation_history(user_id)


if __name__ == "__main__":
    test_redis_connection()
    test_chat_history_manager()
