from .base import CollectorError, FetchResult, make_review_id, text_hash

__all__ = ["CollectorError", "FetchResult", "make_review_id", "text_hash",
           "get_collector"]


def get_collector(name: str):
    """Collector factory. Only the real Yandex collector ships now."""
    from .yandex import YandexCollector
    return YandexCollector()
