"""Application log format with the active request ID; callers log codes and counts only."""

import logging

from app.core.request_context import get_request_id

FORMAT = "%(asctime)s | %(request_id)s | %(levelname)s | %(name)s | %(message)s"


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


def _no_call_addresses(record: logging.LogRecord) -> bool:
    """Uvicorn logs WebSocket paths even without its access log; ours hold a call's token."""
    return "/phone/calls/" not in record.getMessage()


class _AppHandler(logging.StreamHandler):
    """Marker type so repeated configuration never duplicates output."""


def configure_logging(level: str = "INFO") -> None:
    """Configure only the `app` logger; Uvicorn and SDK loggers keep their own settings."""
    # Adding the same filter again has no effect.
    logging.getLogger("uvicorn.error").addFilter(_no_call_addresses)
    logger = logging.getLogger("app")
    logger.setLevel(level)
    handler = next((item for item in logger.handlers if isinstance(item, _AppHandler)), None)
    if handler is None:
        handler = _AppHandler()
        handler.setFormatter(logging.Formatter(FORMAT))
        handler.addFilter(RequestIdFilter())
        logger.addHandler(handler)
    # The handler applies the level too: usage capture lowers one child logger to INFO,
    # and that must not print extra lines when LOG_LEVEL is higher.
    handler.setLevel(level)
