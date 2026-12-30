"""In-process delivery. All registry mutations happen on the application event loop."""

import asyncio
from dataclasses import dataclass, field


@dataclass(eq=False)
class Conn:
    """Одно WebSocket-подключение."""

    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    subs: set[str] = field(default_factory=set)
    # Картинки снимков этой подписки: sid → (omnex-media-ключ → исходная строка data:image/).
    # Живут только пока идёт подписка и очищаются при отписке, замене и отключении.
    media: dict[str, dict[str, str]] = field(default_factory=dict)


class SessionEvents:
    def __init__(self) -> None:
        self.connections: set[Conn] = set()
        self.subscribers: dict[str, set[Conn]] = {}

    def connect(self, conn: Conn) -> None:
        self.connections.add(conn)

    def disconnect(self, conn: Conn) -> None:
        self.connections.discard(conn)
        for sid in tuple(conn.subs):
            self.unsubscribe(conn, sid)

    def subscribe(self, conn: Conn, sid: str) -> None:
        conn.subs.add(sid)
        self.subscribers.setdefault(sid, set()).add(conn)

    def unsubscribe(self, conn: Conn, sid: str) -> None:
        conn.subs.discard(sid)
        conn.media.pop(sid, None)  # ссылки на картинки не переживают подписку
        if subscribers := self.subscribers.get(sid):
            subscribers.discard(conn)
            if not subscribers:
                del self.subscribers[sid]

    def publish(self, sid: str, message: dict) -> None:
        for conn in self.subscribers.get(sid, ()):
            conn.queue.put_nowait(message)

    def broadcast(self, message: dict) -> None:
        for conn in self.connections:
            conn.queue.put_nowait(message)
