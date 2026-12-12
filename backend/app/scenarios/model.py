"""Scenario definition: schema, validation, `when` conditions and `{{…}}` templates."""
from __future__ import annotations

import ast
import glob as globlib
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

STEP_ID = r"^[a-z][a-z0-9_]{0,39}$"
BRANCH = re.compile(r"^(?!/)(?!.*//)(?!.*\.\.)(?!.*@\{)[A-Za-z0-9._/+-]{1,200}(?<![/.])$")
TARGETS = ("@next", "@end", "@skip", "@fail", "@ask")
FAIL_OUTCOMES = {"error", "fail", "failure", "conflict", "timeout", "rejected"}
STEP_OUTCOMES: dict[str, tuple[str, ...]] = {
    "agent": ("done", "error"),
    "command": ("pass", "fail"),
    "approval": ("approved", "rework", "cancelled"),
    "git": ("ok", "conflict", "error"),
    "linear": ("ok", "error"),
    "wait_ci": ("success", "failure", "skipped", "timeout"),
    "wait_reply": ("replied", "timeout"),
    "notify": ("done",),
}
DEFAULT_PROTECTED = ["prod", "main", "master", "preprod"]


class Invalid(ValueError):
    """Readable validation error for the UI."""


# --- step configs -------------------------------------------------------------------------------

class AgentConfig(BaseModel):
    prompt: str = Field(min_length=1, max_length=40000)
    followup: str = Field(default="", max_length=20000)
    model: str = Field(default="", max_length=120)
    effort: str = Field(default="", max_length=20)
    account: str | None = Field(default=None, max_length=100)
    cwd: Literal["workspace", "project", "base"] = "workspace"
    access: Literal["write", "read"] = "write"
    session: Literal["new", "continue"] = "new"
    stand: bool = False
    timeout: int = Field(default=180, ge=1, le=24 * 60)
    guard: Literal["", "same_tree"] = ""
    verdicts: dict[str, str] = Field(default_factory=dict)
    extract: dict[str, str] = Field(default_factory=dict)

    @field_validator("verdicts")
    @classmethod
    def _verdicts(cls, value: dict[str, str]) -> dict[str, str]:
        for key, marker in value.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", key):
                raise ValueError(f"исход «{key}»: латиница в нижнем регистре, цифры и _")
            if key in ("done", "error", "skipped"):
                raise ValueError(f"исход «{key}» зарезервирован")
            if not marker.strip() or len(marker) > 60:
                raise ValueError(f"маркер исхода «{key}» пуст или длиннее 60 символов")
        return value

    @field_validator("extract")
    @classmethod
    def _extract(cls, value: dict[str, str]) -> dict[str, str]:
        for key, pattern in value.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", key):
                raise ValueError(f"поле «{key}»: латиница в нижнем регистре, цифры и _")
            try:
                re.compile(pattern, re.M)
            except re.error as exc:
                raise ValueError(f"регулярное выражение поля «{key}»: {exc}") from None
        return value


class CommandConfig(BaseModel):
    run: str = Field(min_length=1, max_length=4000)
    cwd: Literal["workspace", "project", "base"] = "workspace"
    timeout: int = Field(default=20, ge=1, le=240)


class ApprovalConfig(BaseModel):
    title: str = Field(default="Проверьте результат", max_length=300)
    body: str = Field(default="", max_length=40000)
    edit: str = Field(default="", max_length=40000)
    diff: bool = True


class GitConfig(BaseModel):
    action: Literal["prepare", "push", "merge", "cleanup"]
    branch: str = Field(default="", max_length=300)
    base: str = Field(default="", max_length=200)
    find_existing: bool = False
    target: str = Field(default="", max_length=200)


class LinearConfig(BaseModel):
    action: Literal["state", "comment", "reply"]
    state: str = Field(default="", max_length=100)
    body: str = Field(default="", max_length=40000)

    @model_validator(mode="after")
    def _need(self) -> "LinearConfig":
        if self.action == "state" and not self.state.strip():
            raise ValueError("укажите статус Linear")
        if self.action in ("comment", "reply") and not self.body.strip():
            raise ValueError("укажите текст комментария")
        return self


class WaitCiConfig(BaseModel):
    branch: str = Field(default="", max_length=300)
    sha: str = Field(default="", max_length=300)
    timeout: int = Field(default=40, ge=1, le=600)


class WaitReplyConfig(BaseModel):
    timeout: int = Field(default=168, ge=1, le=24 * 60)


class NotifyConfig(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    level: Literal["info", "warn"] = "info"


CONFIGS: dict[str, type[BaseModel]] = {
    "agent": AgentConfig, "command": CommandConfig, "approval": ApprovalConfig, "git": GitConfig,
    "linear": LinearConfig, "wait_ci": WaitCiConfig, "wait_reply": WaitReplyConfig, "notify": NotifyConfig,
}


class Step(BaseModel):
    id: str = Field(pattern=STEP_ID)
    type: Literal["agent", "command", "approval", "git", "linear", "wait_ci", "wait_reply", "notify"]
    title: str = Field(default="", max_length=200)
    when: str = Field(default="", max_length=1000)
    max_visits: int = Field(default=5, ge=1, le=50)
    on: dict[str, str] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _typed(self) -> "Step":
        try:
            self.config = CONFIGS[self.type].model_validate(self.config).model_dump()
        except ValidationError as exc:
            raise ValueError(_errors(exc)) from None
        if self.when.strip():
            check_condition(self.when)
        if not self.title.strip():
            self.title = self.id
        return self


# --- scenario -----------------------------------------------------------------------------------

class Workspace(BaseModel):
    copy_files: list[str] = Field(default_factory=list, max_length=30)
    link_dirs: list[str] = Field(default_factory=list, max_length=10)
    install: str = Field(default="", max_length=1000)
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("copy_files", "link_dirs")
    @classmethod
    def _relative(cls, value: list[str]) -> list[str]:
        out = []
        for item in value:
            item = item.strip().replace("\\", "/")
            if not item:
                continue
            if item.startswith("/") or re.match(r"^[A-Za-z]:", item) or ".." in item.split("/") or item.split("/")[0] == ".git":
                raise ValueError(f"«{item}»: нужен относительный путь внутри проекта")
            out.append(item)
        return out

    @field_validator("env")
    @classmethod
    def _env(cls, value: dict[str, str]) -> dict[str, str]:
        for key in value:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", key):
                raise ValueError(f"переменная «{key}»: недопустимое имя")
            if key.upper().startswith("GIT_") or key.upper() in ("PATH", "HOME", "USERPROFILE", "ANTHROPIC_API_KEY"):
                raise ValueError(f"переменную «{key}» задавать нельзя")
        return value


class Project(BaseModel):
    cwd: str = Field(default="", max_length=500)
    base_branch: str = Field(default="main", max_length=200)
    remote: str = Field(default="origin", pattern=r"^[A-Za-z0-9._-]{1,60}$")
    protected_branches: list[str] = Field(default_factory=lambda: list(DEFAULT_PROTECTED), max_length=30)
    workspace: Workspace = Field(default_factory=Workspace)

    @field_validator("base_branch")
    @classmethod
    def _base(cls, value: str) -> str:
        value = value.strip()
        if not BRANCH.match(value):
            raise ValueError("недопустимое имя базовой ветки")
        return value


class Stand(BaseModel):
    command: str = Field(min_length=1, max_length=1000)
    port: int = Field(ge=1, le=65535)
    url: str = Field(default="", max_length=300)
    env: dict[str, str] = Field(default_factory=dict)
    startup_timeout: int = Field(default=300, ge=10, le=1800)

    @model_validator(mode="after")
    def _url(self) -> "Stand":
        if not self.url.strip():
            self.url = f"http://localhost:{self.port}"
        if not re.match(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?(/.*)?$", self.url):
            raise ValueError("адрес стенда должен быть локальным: http://localhost:порт")
        return self


class Hours(BaseModel):
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])
    start: str = Field(default="09:00", alias="from", pattern=r"^\d{2}:\d{2}$")
    to: str = Field(default="20:00", pattern=r"^\d{2}:\d{2}$")

    model_config = {"populate_by_name": True}

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[int]) -> list[int]:
        days = sorted({d for d in value if 0 <= d <= 6})
        if not days:
            raise ValueError("выберите дни недели")
        return days


class Trigger(BaseModel):
    kind: Literal["linear_issues", "linear_comments"]
    team: str = Field(min_length=1, max_length=20)
    states: list[str] = Field(default_factory=list, max_length=20)
    labels: list[str] = Field(default_factory=list, max_length=20)
    assignee: Literal["me", "any"] = "me"
    interval: int = Field(default=5, ge=1, le=60)
    hours: Hours | None = None

    @model_validator(mode="after")
    def _need(self) -> "Trigger":
        if self.kind == "linear_issues" and not self.states:
            raise ValueError("выберите статусы задач, которые берёт сценарий")
        return self


class Limits(BaseModel):
    max_parallel: int = Field(default=1, ge=1, le=5)
    max_queue: int = Field(default=10, ge=1, le=100)


class AgentDefaults(BaseModel):
    account: str | None = Field(default=None, max_length=100)
    model: str = Field(default="sonnet", max_length=120)
    effort: str = Field(default="high", max_length=20)


class Scenario(BaseModel):
    id: str = Field(default="", max_length=60)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)
    template: str = Field(default="", max_length=60)
    enabled: bool = False
    project: Project = Field(default_factory=Project)
    stand: Stand | None = None
    trigger: Trigger | None = None
    limits: Limits = Field(default_factory=Limits)
    agent_defaults: AgentDefaults = Field(default_factory=AgentDefaults)
    steps: list[Step] = Field(min_length=1, max_length=60)
    created: float = 0
    updated: float = 0

    @model_validator(mode="after")
    def _graph(self) -> "Scenario":
        ids = [s.id for s in self.steps]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"повторяются id шагов: {', '.join(sorted(dupes))}")
        known = set(ids) | set(TARGETS)
        for step in self.steps:
            for outcome, target in step.on.items():
                if target not in known:
                    raise ValueError(f"шаг «{step.id}»: переход «{outcome}» ведёт в несуществующий шаг «{target}»")
        protected = {b.casefold() for b in self.project.protected_branches}
        for step in self.steps:
            if step.type == "git" and step.config["action"] in ("merge", "push") and step.config.get("target"):
                target = step.config["target"].strip()
                if "{{" not in target and target.casefold() in protected:
                    raise ValueError(f"шаг «{step.id}»: ветка «{target}» защищена — сценарий в неё не публикует")
            if step.type == "agent" and step.config["stand"] and self.stand is None:
                raise ValueError(f"шаг «{step.id}» использует стенд, но стенд не настроен")
        if self.enabled and self.trigger is None:
            self.enabled = False
        return self


def outcomes_of(step: dict) -> list[str]:
    base = list(STEP_OUTCOMES[step["type"]])
    if step["type"] == "agent":
        base = [*step["config"].get("verdicts", {}).keys(), *base]
    return [*base, "skipped"]


def _errors(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        msg = str(err.get("msg", "")).removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)


def validate(data: dict, *, check_cwd=None) -> dict:
    """Validated scenario dict ready to store. Raises Invalid with a readable message."""
    try:
        scenario = Scenario.model_validate(data)
    except ValidationError as exc:
        raise Invalid(_errors(exc)) from None
    except ValueError as exc:
        raise Invalid(str(exc)) from None
    out = scenario.model_dump(by_alias=True)
    if check_cwd is not None:
        if not out["project"]["cwd"]:
            raise Invalid("Выберите папку проекта")
        check_cwd(out["project"]["cwd"])
    out["id"] = out["id"] or f"sc_{uuid.uuid4().hex[:12]}"
    now = time.time()
    out["created"] = out["created"] or now
    out["updated"] = now
    return out


# --- templates: {{path.to.value}} -----------------------------------------------------------------

_TEMPLATE = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")


def lookup(ctx: Any, path: str) -> Any:
    value = ctx
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, (list, tuple)) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
        if value is None:
            return None
    return value


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (list, tuple)):
        return ", ".join(_text(v) for v in value)
    return str(value)


def render(template: str, ctx: dict) -> str:
    return _TEMPLATE.sub(lambda m: _text(lookup(ctx, m.group(1))), template or "")


# --- conditions -----------------------------------------------------------------------------------

_ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.Compare, ast.Eq, ast.NotEq,
            ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Name, ast.Attribute, ast.Constant,
            ast.List, ast.Tuple, ast.Load, ast.Call, ast.BinOp, ast.Add, ast.Subscript, ast.USub)
_FUNCS = ("files", "exists", "len", "lower")


def _parse(expr: str) -> ast.Expression:
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise Invalid(f"условие «{expr}»: синтаксическая ошибка ({exc.msg})") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise Invalid(f"условие «{expr}»: недопустимая конструкция {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords):
            raise Invalid(f"условие «{expr}»: доступны функции {', '.join(_FUNCS)}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise Invalid(f"условие «{expr}»: недопустимое поле")
    return tree


def check_condition(expr: str) -> None:
    _parse(expr)


class _Eval:
    def __init__(self, ctx: dict, root: str | None):
        self.ctx, self.root = ctx, root

    def files(self, pattern: Any) -> int:
        if not self.root or not isinstance(pattern, str) or ".." in pattern.replace("\\", "/").split("/"):
            return 0
        base = Path(self.root)
        return sum(1 for p in globlib.glob(str(base / pattern), recursive=True)
                   if Path(p).resolve().is_relative_to(base.resolve()))

    def exists(self, value: Any) -> bool:
        if isinstance(value, str) and self.root and ("/" in value or "\\" in value or "." in value):
            path = (Path(self.root) / value).resolve()
            if path.is_relative_to(Path(self.root).resolve()) and path.exists():
                return True
        return value not in (None, "", [], {}, 0, False)

    def eval(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return self.eval(node.body)
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                result: Any = True
                for value in node.values:
                    result = self.eval(value)
                    if not result:
                        return result
                return result
            result = False
            for value in node.values:
                result = self.eval(value)
                if result:
                    return result
            return result
        if isinstance(node, ast.UnaryOp):
            value = self.eval(node.operand)
            return (not value) if isinstance(node.op, ast.Not) else -(value or 0)
        if isinstance(node, ast.Compare):
            left = self.eval(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = self.eval(comparator)
                if not self._compare(op, left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Name):
            if node.id in ("true", "True"):
                return True
            if node.id in ("false", "False"):
                return False
            if node.id in ("none", "None", "null"):
                return None
            return self.ctx.get(node.id)
        if isinstance(node, ast.Attribute):
            base = self.eval(node.value)
            return base.get(node.attr) if isinstance(base, dict) else None
        if isinstance(node, ast.Subscript):
            base, key = self.eval(node.value), self.eval(node.slice)
            if isinstance(base, dict):
                return base.get(key)
            if isinstance(base, (list, tuple, str)) and isinstance(key, int) and -len(base) <= key < len(base):
                return base[key]
            return None
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self.eval(e) for e in node.elts]
        if isinstance(node, ast.BinOp):
            left, right = self.eval(node.left), self.eval(node.right)
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                return left + right
            if isinstance(left, list) and isinstance(right, list):
                return left + right
            return _text(left) + _text(right)
        if isinstance(node, ast.Call):
            args = [self.eval(a) for a in node.args]
            name = node.func.id  # type: ignore[attr-defined]
            if name == "len":
                return len(args[0]) if args and isinstance(args[0], (str, list, dict, tuple)) else 0
            if name == "lower":
                return _text(args[0] if args else "").lower()
            return getattr(self, name)(*(args[:1] or [None]))
        raise Invalid("недопустимое выражение")

    @staticmethod
    def _compare(op: ast.cmpop, left: Any, right: Any) -> bool:
        try:
            if isinstance(op, ast.Eq):
                return _norm(left) == _norm(right)
            if isinstance(op, ast.NotEq):
                return _norm(left) != _norm(right)
            if isinstance(op, (ast.In, ast.NotIn)):
                if isinstance(right, (list, tuple)):
                    found = _norm(left) in [_norm(v) for v in right]
                elif isinstance(right, str):
                    found = _text(left).casefold() in right.casefold()
                elif isinstance(right, dict):
                    found = left in right
                else:
                    found = False
                return found if isinstance(op, ast.In) else not found
            left = 0 if left is None else left
            right = 0 if right is None else right
            if isinstance(op, ast.Lt):
                return left < right
            if isinstance(op, ast.LtE):
                return left <= right
            if isinstance(op, ast.Gt):
                return left > right
            if isinstance(op, ast.GtE):
                return left >= right
        except TypeError:
            return False
        return False


def _norm(value: Any) -> Any:
    return value.casefold() if isinstance(value, str) else value


def evaluate(expr: str, ctx: dict, root: str | None = None) -> bool:
    if not expr or not expr.strip():
        return True
    return bool(_Eval(ctx, root if root and os.path.isdir(root) else None).eval(_parse(expr)))
