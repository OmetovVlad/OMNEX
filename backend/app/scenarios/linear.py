"""Linear GraphQL client for scenarios: issues, comments, states. The key comes from the Linear addon."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.services import addons

API = "https://api.linear.app/graphql"
ORIGIN = "https://api.linear.app"

ISSUE_FIELDS = """id identifier title description url priority branchName updatedAt
  state { id name type } labels { nodes { name } } assignee { id name displayName }
  team { id key name }"""


class LinearError(RuntimeError):
    pass


def auth_header() -> str | None:
    """Authorization from an installed addon that talks to api.linear.app, else LINEAR_API_KEY."""
    try:
        with addons._lock:
            index, values = addons._index(), addons._values()
        for key, entry in index.items():
            for net in entry.get("manifest", {}).get("network", []):
                if net.get("origin") == ORIGIN:
                    headers = addons._render(net.get("headers", {}), values.get(key, {}))
                    if headers:
                        for name, value in headers.items():
                            if name.lower() == "authorization" and value:
                                return value
    except Exception:  # addons not configured in tests or broken index: fall back to env
        pass
    key = os.getenv("LINEAR_API_KEY", "").strip()
    return key or None


def configured() -> bool:
    return auth_header() is not None


def gql(query: str, variables: dict | None = None, timeout: int = 30) -> dict:
    header = auth_header()
    if not header:
        raise LinearError("Linear не подключён: установите аддон Linear и укажите ключ API")
    body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    req = Request(API, data=body, headers={"Authorization": header, "Content-Type": "application/json",
                                           "User-Agent": "omnex-scenarios"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403):
            raise LinearError("Linear отклонил ключ API") from None
        raise LinearError(f"Linear API {exc.code}: {detail}") from None
    except (URLError, TimeoutError) as exc:
        raise LinearError(f"Linear недоступен: {exc}") from None
    if data.get("errors"):
        raise LinearError("Linear: " + "; ".join(e.get("message", "") for e in data["errors"])[:500])
    return data.get("data") or {}


def viewer() -> dict:
    return gql("query { viewer { id name displayName email } }")["viewer"]


def teams() -> list[dict]:
    data = gql("query { teams(first: 100) { nodes { id key name } } }")
    return data["teams"]["nodes"]


def team_meta(key: str) -> dict:
    data = gql("""query($key: String!) { teams(first: 1, filter: {key: {eq: $key}}) { nodes {
        id key name states(first: 50) { nodes { id name type position } } } } }""", {"key": key})
    nodes = data["teams"]["nodes"]
    if not nodes:
        raise LinearError(f"Команда {key} не найдена в Linear")
    team = nodes[0]
    states = sorted(team["states"]["nodes"], key=lambda s: s.get("position") or 0)
    found = gql("""query($id: ID) { issueLabels(first: 200, filter: {or: [{team: {id: {eq: $id}}}, {team: {null: true}}]}) {
        nodes { name } } }""", {"id": team["id"]})
    labels = sorted({label["name"] for label in found["issueLabels"]["nodes"]})
    return {"id": team["id"], "key": team["key"], "name": team["name"],
            "states": [{"id": s["id"], "name": s["name"], "type": s["type"]} for s in states], "labels": labels}


def _issue(node: dict) -> dict:
    return {"id": node["id"], "identifier": node["identifier"], "title": node["title"],
            "description": node.get("description") or "", "url": node.get("url") or "",
            "priority": node.get("priority"), "branch_name": node.get("branchName") or "",
            "updated_at": node.get("updatedAt"), "state": (node.get("state") or {}).get("name", ""),
            "state_type": (node.get("state") or {}).get("type", ""),
            "labels": [n["name"] for n in (node.get("labels") or {}).get("nodes", [])],
            "assignee": ((node.get("assignee") or {}).get("displayName") or (node.get("assignee") or {}).get("name") or ""),
            "team": (node.get("team") or {}).get("key", ""), "team_id": (node.get("team") or {}).get("id", "")}


def find_issues(team: str, states: list[str], labels: list[str], assignee: str) -> list[dict]:
    filt: dict = {"team": {"key": {"eq": team}}, "state": {"name": {"in": states}}}
    if assignee == "me":
        filt["assignee"] = {"isMe": {"eq": True}}
    if labels:
        filt["labels"] = {"some": {"name": {"in": labels}}}
    data = gql(f"""query($filter: IssueFilter) {{ issues(filter: $filter, first: 50, orderBy: updatedAt) {{
        nodes {{ {ISSUE_FIELDS} }} }} }}""", {"filter": filt})
    return [_issue(n) for n in data["issues"]["nodes"]]


def issue(ref: str, comments: int = 40) -> dict:
    """Issue by id or identifier (SL-123) with recent comments as text."""
    data = gql(f"""query($id: String!) {{ issue(id: $id) {{ {ISSUE_FIELDS}
        comments(last: {comments}) {{ nodes {{ id body createdAt url user {{ id name displayName }} parent {{ id }} }} }} }} }}""",
               {"id": ref})
    node = data.get("issue")
    if not node:
        raise LinearError(f"Задача {ref} не найдена")
    out = _issue(node)
    items = sorted((node.get("comments") or {}).get("nodes", []), key=lambda c: c.get("createdAt") or "")
    out["comment_list"] = [{"id": c["id"], "body": c.get("body") or "", "at": c.get("createdAt"),
                            "url": c.get("url"), "author": (c.get("user") or {}).get("displayName")
                            or (c.get("user") or {}).get("name") or "?", "author_id": (c.get("user") or {}).get("id"),
                            "parent_id": (c.get("parent") or {}).get("id")} for c in items]
    out["comments"] = "\n\n".join(f"— {c['author']} ({(c['at'] or '')[:16].replace('T', ' ')}):\n{c['body']}"
                                  for c in out["comment_list"]) or "(комментариев нет)"
    return out


def new_comments(team: str, since: str, viewer_id: str, mention: str) -> list[dict]:
    """Comments by other people after `since` on my issues or mentioning me."""
    filt = {"createdAt": {"gt": since}, "user": {"isMe": {"eq": False}},
            "issue": {"team": {"key": {"eq": team}}},
            "or": [{"issue": {"assignee": {"isMe": {"eq": True}}}}]}
    if mention:
        filt["or"].append({"body": {"containsIgnoreCase": mention}})
    data = gql("""query($filter: CommentFilter) { comments(filter: $filter, first: 50, orderBy: createdAt) {
        nodes { id body createdAt url user { id name displayName isMe } parent { id }
                issue { id identifier title url } } } }""", {"filter": filt})
    out = []
    for c in data["comments"]["nodes"]:
        user = c.get("user") or {}
        if not user or user.get("isMe") or user.get("id") == viewer_id:
            continue
        out.append({"id": c["id"], "body": c.get("body") or "", "at": c.get("createdAt"), "url": c.get("url"),
                    "author": user.get("displayName") or user.get("name") or "?",
                    "parent_id": (c.get("parent") or {}).get("id"), "issue": c.get("issue") or {}})
    return sorted(out, key=lambda c: c["at"] or "")


def set_state(issue_id: str, team_key: str, state_name: str) -> str:
    meta = team_meta(team_key)
    state = next((s for s in meta["states"] if s["name"].casefold() == state_name.casefold()), None)
    if state is None:
        raise LinearError(f"В команде {team_key} нет статуса «{state_name}»")
    data = gql("""mutation($id: String!, $state: String!) { issueUpdate(id: $id, input: {stateId: $state}) {
        success issue { state { name } } } }""", {"id": issue_id, "state": state["id"]})
    if not data["issueUpdate"]["success"]:
        raise LinearError("Linear не изменил статус")
    return data["issueUpdate"]["issue"]["state"]["name"]


def comment(issue_id: str, body: str, parent_id: str | None = None) -> dict:
    payload = {"issueId": issue_id, "body": body}
    if parent_id:
        payload["parentId"] = parent_id
    data = gql("""mutation($input: CommentCreateInput!) { commentCreate(input: $input) {
        success comment { id url createdAt } } }""", {"input": payload})
    if not data["commentCreate"]["success"]:
        raise LinearError("Linear не сохранил комментарий")
    return data["commentCreate"]["comment"]


def replies_after(issue_id: str, after: str, viewer_id: str) -> list[dict]:
    """Comments by others on the issue newer than `after` (ISO)."""
    found = issue(issue_id, comments=50)
    return [c for c in found["comment_list"] if (c["at"] or "") > after and c["author_id"] != viewer_id]


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def in_hours(hours: dict | None, now: float | None = None) -> bool:
    if not hours:
        return True
    moment = datetime.fromtimestamp(now or time.time())
    if moment.weekday() not in hours.get("days", []):
        return False
    hm = moment.strftime("%H:%M")
    start, end = hours.get("from", "00:00"), hours.get("to", "23:59")
    return start <= hm < end if start <= end else (hm >= start or hm < end)
