"""Filesystem tools for a single Codex executor's configured working directory."""

from codecs import BOM_UTF8
import json
import os
from pathlib import Path

if __package__:
    from .delegation_mcp import main
else:
    from delegation_mcp import main

MAX_BYTES = 2 * 1024 * 1024
READ = ("list_files", "read_file")
WRITE = ("write_file", "replace_text")


def tool(name, description, required=(), **properties):
    return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": {
        "path": {"type": "string", "description": "Path relative to the project folder"}, **properties},
        "required": ["path", *required], "additionalProperties": False}}


TOOLS = [
    tool("list_files", "List files and folders in a project directory. Use . for the working directory."),
    tool("read_file", "Read a range of lines from a UTF-8 project file.",
         line={"type": "integer", "minimum": 1}, count={"type": "integer", "minimum": 1, "maximum": 300}),
    tool("write_file", "Create a UTF-8 file or replace its entire content inside the task worktree.",
         ("content",), content={"type": "string"}),
    tool("replace_text", "Replace a unique exact text fragment in a UTF-8 file inside the task worktree.",
         ("old", "new"), old={"type": "string"}, new={"type": "string"}),
]


class Workspace:
    def __init__(self, path, writable=False):
        self.root = Path(path).resolve(strict=True)
        self.writable = writable

    def path(self, raw):
        if not isinstance(raw, str) or not raw or len(raw) > 1024:
            raise ValueError("Укажите путь в папке проекта")
        source = self.root / raw
        target = source.resolve()
        if (not source.is_relative_to(self.root) or not target.is_relative_to(self.root)
                or any(p.casefold() == ".git" for p in (*source.relative_to(self.root).parts,
                                                         *target.relative_to(self.root).parts))):
            raise ValueError("Путь вне доступной папки проекта")
        return target

    @staticmethod
    def read(path):
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise ValueError("Требуется текстовый файл не больше 2 МиБ")
        return path.read_bytes().decode("utf-8-sig")

    def call(self, name, args):
        if name not in READ and (not self.writable or name not in WRITE):
            raise ValueError("Инструмент недоступен для этого задания")
        path = self.path(args.get("path"))
        if name == "list_files":
            children = sorted((p for p in path.iterdir() if p.name.casefold() != ".git"), key=lambda p: p.name.casefold())
            return {"entries": [{"name": p.name, "directory": p.is_dir()} for p in children[:250]],
                    "truncated": len(children) > 250}
        if name == "read_file":
            lines = self.read(path).splitlines(keepends=True)
            first = min(max(1, int(args.get("line", 1))), len(lines) + 1)
            count = min(max(1, int(args.get("count", 200))), 300)
            content = "".join(lines[first - 1:first - 1 + count])
            return {"line": first, "total_lines": len(lines), "content": content[:60000], "truncated": len(content) > 60000}
        if name == "replace_text":
            old, new = args.get("old"), args.get("new")
            if not isinstance(old, str) or not old or not isinstance(new, str):
                raise ValueError("Укажите текст для замены и новый текст")
            content = self.read(path)
            # The model may write LF in its request while the repository uses CRLF.
            if content.count(old) == 0 and "\r\n" in content:
                old = old.replace("\r\n", "\n").replace("\n", "\r\n")
                new = new.replace("\r\n", "\n").replace("\n", "\r\n")
            if content.count(old) != 1:
                raise ValueError("Фрагмент должен встречаться в файле ровно один раз")
            value = content.replace(old, new, 1)
        else:
            value = args.get("content")
        if not isinstance(value, str):
            raise ValueError("Укажите содержимое файла")
        data = value.encode("utf-8")
        if path.is_file() and not data.startswith(BOM_UTF8):
            with path.open("rb") as current:
                if current.read(len(BOM_UTF8)) == BOM_UTF8:
                    data = BOM_UTF8 + data
        if len(data) > MAX_BYTES:
            raise ValueError("Максимальный размер файла — 2 МиБ")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"written": str(path.relative_to(self.root)), "bytes": len(data)}

    def handle(self, message):
        method = message.get("method")
        params = message.get("params") or {}
        if method == "initialize":
            return {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                    "serverInfo": {"name": "webapp-workspace", "version": "1.0.0"},
                    "instructions": "Use these file tools to read and edit the assigned project workspace."}
        if method == "tools/list":
            return {"tools": TOOLS if self.writable else TOOLS[:len(READ)]}
        if method == "ping":
            return {}
        if method == "tools/call":
            error = False
            try:
                result = self.call(params.get("name"), params.get("arguments") or {})
            except (OSError, ValueError, TypeError) as exc:
                result, error = {"error": str(exc)}, True
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "isError": error}
        raise ValueError("Method not found")


if __name__ == "__main__":
    main(Workspace(os.environ["WEBAPP_WORKER_ROOT"], os.environ.get("WEBAPP_WORKER_EDIT") == "1").handle)
