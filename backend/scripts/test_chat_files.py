"""send_files: the agent sends files into the user's chat (copy to data/outbox, MCP bridge, Codex args)."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from app import chat_files, chat_files_mcp
from app.chat_files import ChatFiles
from app.codex import webapp_mcp_args
from app.config import path_in_roots


class ChatFilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.project, self.outside, data = base / "project", base / "outside", base / "data"
        for folder in (self.project, self.outside, data):
            folder.mkdir()
        cfg = SimpleNamespace(data_dir=data, port=8787,
                              path_allowed=lambda p: path_in_roots(p, (str(self.project),)))
        self.files = ChatFiles(cfg)
        # temp dir is allowed by default; point it away so "outside" really is outside
        patcher = patch.object(chat_files.tempfile, "gettempdir", return_value=str(base / "tmp"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, folder, name, data=b"\x89PNG data"):
        path = folder / name
        path.write_bytes(data)
        return path

    def test_copies_files_in_order_and_keeps_copy_after_source_is_deleted(self):
        image = self.make(self.project, "график.png")
        doc = self.make(self.project, "отчёт.pdf", b"%PDF")
        result = self.files.send([str(image), str(doc)], "  Готово  ")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["caption"], "Готово")
        self.assertEqual([(f["name"], f["kind"]) for f in result["files"]], [("график.png", "image"), ("отчёт.pdf", "file")])
        copy = Path(result["files"][0]["path"])
        self.assertTrue(self.files.contains(copy))
        image.unlink()
        self.assertEqual(copy.read_bytes(), b"\x89PNG data")
        self.assertEqual(result["files"][0]["source"], str(image))

    def test_resending_sent_file_does_not_copy_it_again(self):
        first = self.files.send([str(self.make(self.project, "a.mp4"))])["files"][0]
        again = self.files.send([first["path"]])["files"][0]
        self.assertEqual(again["path"], str(Path(first["path"]).resolve()))
        self.assertEqual((again["name"], again["kind"]), ("a.mp4", "video"))
        self.assertEqual(len(list(self.files.root.rglob("*"))), 2)  # date folder + one file

    def test_rejects_invalid_requests_before_copying_anything(self):
        good = str(self.make(self.project, "ok.png"))
        outside = str(self.make(self.outside, "secret.png"))
        cases = {
            "relative": [good, "ok.png"],
            "missing": [good, str(self.project / "nope.png")],
            "directory": [good, str(self.project)],
            "outside roots": [good, outside],
            "empty list": [],
            "not a list": good,
            "too many": [good] * 11,
        }
        for label, paths in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                self.files.send(paths)
        self.assertFalse(self.files.root.exists())

    def test_size_limit_and_allowed_extra_folders(self):
        with patch.object(chat_files, "MAX_BYTES", 3):
            with self.assertRaisesRegex(ValueError, "50 МБ"):
                self.files.send([str(self.make(self.project, "big.png", b"1234"))])
        uploads = self.files.cfg.data_dir / "uploads"
        uploads.mkdir()
        self.assertEqual(self.files.send([str(self.make(uploads, "u.txt"))])["files"][0]["kind"], "file")
        tmp = Path(chat_files.tempfile.gettempdir())
        tmp.mkdir()
        self.assertEqual(self.files.send([str(self.make(tmp, "shot.jpeg"))])["files"][0]["kind"], "image")

    def test_token_is_bound_to_session(self):
        token = self.files.token("s1")
        self.assertTrue(self.files.authorized("s1", f"Bearer {token}"))
        self.assertFalse(self.files.authorized("s2", f"Bearer {token}"))
        self.assertFalse(self.files.authorized("s1", ""))

    def test_codex_gets_preapproved_chat_server(self):
        args = webapp_mcp_args(SimpleNamespace(chat_files=self.files), "sid-1")
        self.assertIn('mcp_servers.webapp_chat.tools.send_files.approval_mode="approve"', args)
        env = next(a for a in args if a.startswith("mcp_servers.webapp_chat.env="))
        self.assertIn('"WEBAPP_CHAT_SID" = "sid-1"', env)


class BridgeTests(unittest.TestCase):
    def test_lists_tool_with_instructions(self):
        init = chat_files_mcp.handle({"method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertIn("send_files", init["instructions"])
        tools = chat_files_mcp.handle({"method": "tools/list"})["tools"]
        self.assertEqual([t["name"] for t in tools], ["send_files"])
        self.assertIs(tools[0]["_meta"]["anthropic/alwaysLoad"], True)

    def test_tolerates_path_argument_variants(self):
        for args in ({"paths": ["D:/a.png"]}, {"files": '["D:/a.png"]'}, {"path": "D:/a.png"}, {"file_path": " D:/a.png "}):
            with self.subTest(args):
                self.assertEqual(chat_files_mcp.paths_of(args), ["D:/a.png"])
        self.assertIsNone(chat_files_mcp.paths_of({}))

    @patch.dict("os.environ", {"WEBAPP_CHAT_SID": "s1", "WEBAPP_CHAT_URL": "http://127.0.0.1:1/api/chat/agent",
                               "WEBAPP_CHAT_TOKEN": "t"})
    def test_call_forwards_paths_and_reports_errors(self):
        sent = {"status": "sent", "files": [{"name": "a.png"}]}
        with patch.object(chat_files_mcp, "urlopen", return_value=io.BytesIO(json.dumps(sent).encode())) as urlopen:
            reply = chat_files_mcp.handle({"method": "tools/call", "params": {
                "name": "send_files", "arguments": {"paths": ["D:/a.png"], "caption": "x"}}})
        request = urlopen.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"sid": "s1", "paths": ["D:/a.png"], "caption": "x"})
        self.assertEqual(request.get_header("Authorization"), "Bearer t")
        self.assertFalse(reply["isError"])
        self.assertEqual(json.loads(reply["content"][0]["text"]), sent)

        error = HTTPError("u", 400, "Bad", {}, io.BytesIO(json.dumps({"detail": "Файл не найден: D:/a.png"}).encode()))
        with patch.object(chat_files_mcp, "urlopen", side_effect=error):
            reply = chat_files_mcp.handle({"method": "tools/call", "params": {"name": "send_files", "arguments": {"paths": ["D:/a.png"]}}})
        self.assertTrue(reply["isError"])
        self.assertIn("Файл не найден", reply["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
