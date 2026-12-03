"""Проверка API проводника на тестовом бэкенде: python scripts/test_fs.py <порт>"""
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(__file__))
import api_client as A  # noqa: E402

A.BASE = f"http://127.0.0.1:{sys.argv[1] if len(sys.argv) > 1 else 8788}"
t = A.token()
r = A.call("GET", "/api/fs/roots", None, t)
print("диски:", [d["name"] for d in r["drives"]], "| места:", [p["name"] for p in r["places"]])
l = A.call("GET", "/api/fs/list?path=" + urllib.parse.quote("C:\\"), None, t)
print("C:\\ :", len(l["entries"]), "элементов, скрытых:", l["hidden_count"], "| первые:", [e["name"] for e in l["entries"][:6]])
m = A.call("POST", "/api/fs/mkdir", {"path": r"D:\Projects", "name": "claude-web-mkdir-test"}, t)
print("mkdir:", m)
print("повтор:", A.call("POST", "/api/fs/mkdir", {"path": r"D:\Projects", "name": "claude-web-mkdir-test"}, t).get("HTTP"))
print("плохое имя:", A.call("POST", "/api/fs/mkdir", {"path": r"D:\Projects", "name": "a/b"}, t).get("HTTP"))
os.rmdir(m["path"])
print("тестовая папка удалена")
print("сессия в C:\\Users:", A.call("POST", "/api/sessions", {"cwd": r"C:\Users"}, t).get("cwd"))
