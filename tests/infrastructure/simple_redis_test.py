"""Direct Redis smoke test for a dedicated test instance."""

import os
from uuid import uuid4

import redis
from dotenv import load_dotenv

load_dotenv()


def test_redis():
    with redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_CUSTOM_PORT", 6379)),
        password=(os.getenv("REDIS_PASSWORD") or "").strip() or None,
        decode_responses=True,
    ) as client:
        assert client.ping()
        key = f"test:maya_sawa:{uuid4()}"
        try:
            assert client.set(key, "Hello Redis!", ex=60)
            assert client.get(key) == "Hello Redis!"
        finally:
            client.delete(key)


if __name__ == "__main__":
    test_redis()
