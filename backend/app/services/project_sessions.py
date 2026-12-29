"""Operations spanning both stored sessions and live conversations."""

from collections.abc import Callable
from typing import Protocol

from app.core.exceptions import Conflict, InvalidInput, NotFound
from app.entities.project import Project
from app.repositories.project_links import ProjectLinks
from app.services.projects import ProjectService, _folder


class ConversationLinks(Protocol):
    def folder_in_use(self, path: str) -> bool: ...
    def detach_project(self, project_id: str) -> int: ...


class ProjectSessionService:
    def __init__(
        self,
        projects: ProjectService,
        chats: ConversationLinks,
        sessions: ProjectLinks,
        check_lead: Callable[[dict], dict],
    ):
        self.projects = projects
        self.chats = chats
        self.sessions = sessions
        self.check_lead = check_lead

    def set_orchestrator(self, project_id: str, value: dict | None) -> Project:
        try:
            settings = self.check_lead(value) if value else None
        except ValueError as exc:
            raise InvalidInput(str(exc)) from None
        return self.projects.set_orchestrator(project_id, settings)

    def delete(self, project_id: str) -> None:
        if self.projects.get(project_id) is None:
            raise NotFound("Проект не найден")
        # Remove the project last. If one file is busy the operation can be retried.
        self.sessions.detach(project_id)
        self.chats.detach_project(project_id)
        self.projects.delete(project_id)

    def remove_folder(self, project_id: str, path: str) -> Project:
        project = self.projects.get(project_id)
        if project is None:
            raise InvalidInput("Проект не найден")
        if _folder(project, path).primary:
            raise InvalidInput("Нельзя убрать основную папку — сначала назначьте основную другую")
        if self.chats.folder_in_use(path) or self.sessions.folder_in_use(path):
            raise Conflict("В папке есть чаты — сначала перенесите их в другую папку")
        return self.projects.remove_folder(project_id, path)
