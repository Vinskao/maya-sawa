"""The one place that names the Gemini text model (owner 2026-12-14: 2.5 Flash-Lite, the cheapest).

SPARE is used only when MODEL fails: Google retired 2.5 Flash for this key on 2026-11-28, so a pinned name can stop
working without notice. Embeddings have their own model (services/embedding_service.py).
"""
MODEL = "gemini-2.5-flash-lite"
SPARE = "gemini-flash-lite-latest"
