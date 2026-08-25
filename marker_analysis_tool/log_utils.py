from __future__ import annotations

import logging
from collections import deque
from pathlib import Path


class InMemoryLogHandler(logging.Handler):
    """Simple in-memory log buffer for capturing recent log lines."""

    def __init__(self, max_entries: int = 5000) -> None:
        super().__init__()
        self._records: deque[str] = deque(maxlen=max_entries)

    def emit(self, record: logging.LogRecord) -> None:  # pragma: no cover - side-effect only
        try:
            message = self.format(record)
        except Exception:  # pragma: no cover - formatting errors are rare
            message = record.getMessage()
        self._records.append(message)

    def get_text(self) -> str:
        """Return buffered log lines as a single string."""
        return "\n".join(self._records)


class FlushingFileHandler(logging.FileHandler):
    """FileHandler that flushes after every emit so logs survive hard freezes."""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        try:
            self.flush()
        except Exception:
            pass


def setup_logging(log_level: str = "INFO") -> InMemoryLogHandler:
    """Configure root logging with console + in-memory buffer + auto-flushing file.

    Console/memory use the requested log_level.
    The file handler always captures DEBUG so [PERF] timing lines are written even
    when the console is set to INFO.
    """
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"
    )

    console_level = getattr(logging, log_level.upper(), logging.INFO)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.setLevel(console_level)

    memory_handler = InMemoryLogHandler()
    memory_handler.setFormatter(formatter)
    memory_handler.setLevel(console_level)

    root = logging.getLogger()
    # Set root to DEBUG so file handler can receive everything;
    # individual handlers filter to their own level.
    root.setLevel(logging.DEBUG)

    if not root.handlers:
        root.addHandler(stream_handler)
    else:
        # Update existing stream handlers to respect the requested level
        for h in root.handlers:
            if isinstance(h, logging.StreamHandler) and not isinstance(h, FlushingFileHandler):
                h.setLevel(console_level)
    root.addHandler(memory_handler)

    # Always write to a persistent log file (auto-flush so it survives freezes)
    log_path = Path.home() / ".marker_analysis_tool" / "markerpilot-debug.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = FlushingFileHandler(str(log_path), encoding="utf-8")
        file_handler.setFormatter(formatter)
        # File always captures DEBUG for post-freeze analysis
        file_handler.setLevel(logging.DEBUG)
        root.addHandler(file_handler)
    except Exception as exc:
        root.warning("Could not open debug log file %s: %s", log_path, exc)

    root.info("=== MarkerPilot started — debug log: %s ===", log_path)
    return memory_handler


def get_log_text() -> str:
    """Return buffered log lines if logging was initialized."""
    handler = _get_memory_handler()
    if handler:
        return handler.get_text()
    return ""


def save_logs(path: Path) -> Path:
    """Persist buffered logs to disk."""
    path = Path(path)
    logs = get_log_text()
    path.write_text(logs, encoding="utf-8")
    return path


def _get_memory_handler() -> InMemoryLogHandler | None:
    """Find the attached in-memory handler on the root logger."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, InMemoryLogHandler):
            return handler
    return None
