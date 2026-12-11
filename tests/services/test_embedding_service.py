import math
from unittest.mock import patch, MagicMock

from maya_sawa.services import embedding_service as es


def _svc(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    es.EmbeddingService._instance = None
    es._service_instance = None
    return es.get_embedding_service()


def _resp(n, dim=1536):
    r = MagicMock()
    r.json.return_value = {"embeddings": [{"values": [3.0, 4.0] + [0.0] * (dim - 2)} for _ in range(n)]}
    return r


def test_query_uses_gemini_with_query_task_and_1536_dims(monkeypatch):
    svc = _svc(monkeypatch)
    with patch.object(es.httpx, "post", return_value=_resp(1)) as post:
        v = svc.embed_query("hi")
    url = post.call_args.args[0]
    body = post.call_args.kwargs["json"]["requests"][0]
    assert "gemini-embedding-001:batchEmbedContents" in url
    assert body["taskType"] == "RETRIEVAL_QUERY" and body["outputDimensionality"] == 1536
    assert post.call_args.kwargs["headers"]["x-goog-api-key"] == "k"
    assert len(v) == 1536 and math.isclose(v[0], 0.6) and math.isclose(v[1], 0.8)   # normalized


def test_documents_are_batched_by_100(monkeypatch):
    svc = _svc(monkeypatch)
    with patch.object(es.httpx, "post", side_effect=[_resp(100), _resp(50)]) as post:
        out = svc.embed_documents(["t"] * 150)
    assert post.call_count == 2 and len(out) == 150
    assert post.call_args.kwargs["json"]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"


def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    es.EmbeddingService._instance = None
    es._service_instance = None
    try:
        es.get_embedding_service().embed_query("x")
        assert False
    except RuntimeError:
        pass
