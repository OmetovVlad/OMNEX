"""Preserve comments, unrelated settings and concurrent edits to Codex config."""

import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

import tomlkit
from tomlkit.toml_document import TOMLDocument

from app.core.exceptions import Conflict, StorageFailure


class McpRepository:
    def __init__(self, home: Path, sync: Callable[[], None]):
        self.path = home / "config.toml"
        self.sync = sync
        self.lock = Lock()

    def _content(self) -> bytes:
        return self.path.read_bytes() if self.path.exists() else b""

    def _read(self) -> tuple[bytes, TOMLDocument]:
        self.sync()
        data = self._content()
        return data, tomlkit.parse(data.decode("utf-8"))

    def servers(self) -> dict:
        try:
            with self.lock:
                _, doc = self._read()
                return doc.get("mcp_servers", {})
        except (OSError, ValueError, TypeError, AttributeError):
            raise StorageFailure("Не удалось прочитать конфигурацию Codex") from None

    @contextmanager
    def edit(self) -> Iterator[dict]:
        try:
            with self.lock:
                original, doc = self._read()
                if "mcp_servers" not in doc:
                    doc["mcp_servers"] = tomlkit.table()
                servers = doc["mcp_servers"]
                if not isinstance(servers, dict):
                    raise ValueError
                yield servers
                self._write(original, doc)
        except (OSError, ValueError, TypeError, AttributeError):
            raise StorageFailure("Не удалось сохранить конфигурацию Codex") from None

    def _write(self, original: bytes, doc: TOMLDocument) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".mcp-", suffix=".toml", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(tomlkit.dumps(doc))
            if self._content() != original:
                raise Conflict("Конфигурация Codex изменилась. Повторите действие.")
            os.replace(tmp, self.path)
            self.sync()
        finally:
            Path(tmp).unlink(missing_ok=True)
