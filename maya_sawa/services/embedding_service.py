"""
向量嵌入服務 (Embedding Service)

這是一個服務層類，封裝 AI 向量嵌入的生成邏輯。
相當於 Java 的 EmbeddingService 或 VectorService。

功能：
- 將文字轉換為向量嵌入 (AI 數字指紋)
- 批量處理文檔向量化
- 統一的嵌入模型管理
- 支持不同的嵌入模型配置

設計理念：
- 服務層封裝：將 OpenAI API 調用封裝在服務層
- 單一職責：只負責向量生成，不涉及數據庫操作
- 可重用：可被多個模組共用（API、數據庫層、業務層）
- 懶加載：只在需要時初始化嵌入模型

Java 對應概念：
```java
@Service
public class EmbeddingService {
    @Autowired
    private OpenAIClient openAIClient;
    
    public List<Float> generateEmbedding(String text) { ... }
    public List<List<Float>> batchGenerateEmbeddings(List<String> texts) { ... }
}
```

使用方式：
```python
# 獲取服務實例
service = get_embedding_service()

# 生成單個向量
vector = service.generate_embedding("你好")

# 批量生成向量
vectors = service.batch_generate_embeddings(["你好", "世界"])
```

作者: Maya Sawa Team
版本: 0.3.0
"""

import math
import os
import logging
from typing import List, Optional, Dict, Any

import httpx

from . import gemini_budget

logger = logging.getLogger(__name__)

GEMINI_EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:{method}"
MAX_CHARS = 8000        # keep each text well under the model's 2048-token input limit
BATCH_SIZE = 100        # batchEmbedContents accepts at most 100 texts per call


def _normalize(vector: List[float]) -> List[float]:
    """Gemini only normalizes the full 3072-dim output; truncated vectors must be normalized by the caller."""
    norm = math.sqrt(sum(v * v for v in vector))
    return [v / norm for v in vector] if norm else vector


class EmbeddingService:
    """Text embeddings through the Gemini API (gemini-embedding-001, the cheapest Gemini embedding model).

    Replaces OpenAI text-embedding-3-small. Output is truncated to 1536 dims so the existing
    vector(1536) columns stay; stored OpenAI vectors are in a different space and must be re-embedded.
    """

    _instance: Optional['EmbeddingService'] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not hasattr(self, '_initialized'):
            self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
            self.model_name = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
            self.embedding_dimensions = int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))
            self.timeout = float(os.getenv("EMBEDDING_TIMEOUT_SECONDS", "30"))
            self._initialized = True
            logger.info(f"EmbeddingService initialized with model: {self.model_name}")

    @property
    def embeddings(self) -> 'EmbeddingService':
        """Kept for callers that expect a LangChain-style object with embed_query/embed_documents."""
        return self

    def _request(self, text: str, task_type: str) -> Dict[str, Any]:
        return {
            "model": f"models/{self.model_name}",
            "content": {"parts": [{"text": (text or "")[:MAX_CHARS]}]},
            "taskType": task_type,
            "outputDimensionality": self.embedding_dimensions,
        }

    def _post(self, method: str, body: Dict[str, Any]) -> Dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY not configured")
        gemini_budget.reserve(self.model_name, sum(len(r["content"]["parts"][0]["text"]) for r in body["requests"]), 0)
        response = httpx.post(
            GEMINI_EMBED_URL.format(model=self.model_name, method=method),
            headers={"x-goog-api-key": self.api_key},
            json=body,
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    def _embed(self, texts: List[str], task_type: str) -> List[List[float]]:
        vectors: List[List[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            chunk = texts[start:start + BATCH_SIZE]
            data = self._post("batchEmbedContents", {"requests": [self._request(t, task_type) for t in chunk]})
            vectors.extend(_normalize(item["values"]) for item in data["embeddings"])
        return vectors

    def generate_embedding(self, text: str) -> List[float]:
        """Embed one text for storage (articles, people, commits)."""
        try:
            return self._embed([text], "RETRIEVAL_DOCUMENT")[0]
        except Exception as e:
            logger.error(f"Failed to generate embedding: {str(e)}")
            raise

    def batch_generate_embeddings(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        try:
            return self._embed(texts, "RETRIEVAL_DOCUMENT")
        except Exception as e:
            logger.error(f"Failed to batch generate embeddings: {str(e)}")
            raise

    def embed_query(self, query: str) -> List[float]:
        """Embed a search query (uses the query task type, which matches documents better)."""
        try:
            return self._embed([query], "RETRIEVAL_QUERY")[0]
        except Exception as e:
            logger.error(f"Failed to generate query embedding: {str(e)}")
            raise

    def embed_documents(self, documents: List[str]) -> List[List[float]]:
        return self.batch_generate_embeddings(documents)

    def get_embedding_info(self) -> Dict[str, Any]:
        return {
            "provider": "gemini",
            "model_name": self.model_name,
            "dimensions": self.embedding_dimensions,
            "initialized": bool(self.api_key),
        }


_service_instance: Optional[EmbeddingService] = None


def get_embedding_service() -> EmbeddingService:
    global _service_instance
    if _service_instance is None:
        _service_instance = EmbeddingService()
    return _service_instance
