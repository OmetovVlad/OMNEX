import re
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from app.core.exceptions import InvalidInput

RESERVED = ("webapp_browser", "webapp_chat")  # встроенные серверы WebApp


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    transport: str
    url: str = Field(default="", max_length=4096)
    command: str = Field(default="", max_length=4096)
    args: list[str] = Field(default_factory=list, max_length=200)
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    bearerTokenEnvVar: str = ""


def validate_name(name: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in RESERVED:
        raise InvalidInput(
            "Имя: латинские буквы, цифры, _ и -. Имена webapp_browser и webapp_chat зарезервированы."
        )


def server_config(body: ServerIn) -> dict:
    validate_name(body.name)
    if body.transport == "http":
        try:
            url = urlsplit(body.url)
            valid = url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
        except ValueError:
            valid = False
        if not valid or re.search(r"[{}\s]", body.url):
            raise InvalidInput("Укажите полный HTTP(S) URL и заполните переменные в адресе")
        if any(not k.strip() or re.search(r"[\r\n]", k + v) for k, v in body.headers.items()):
            raise InvalidInput("Некорректный HTTP-заголовок")
        out: dict = {"url": body.url}
        if body.headers:
            out["http_headers"] = body.headers
        if body.bearerTokenEnvVar:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", body.bearerTokenEnvVar):
                raise InvalidInput("Некорректное имя переменной токена")
            out["bearer_token_env_var"] = body.bearerTokenEnvVar
        return out
    if body.transport != "stdio" or not body.command.strip() or body.command.startswith("-"):
        raise InvalidInput("Укажите команду для stdio или выберите HTTP")
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) for key in body.env):
        raise InvalidInput("Некорректное имя переменной окружения")
    return {"command": body.command.strip(), "args": body.args, "env": body.env}
