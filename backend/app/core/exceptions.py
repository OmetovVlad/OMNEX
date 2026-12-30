"""Application errors with messages safe for clients."""


class AppError(Exception):
    pass


class InvalidInput(AppError, ValueError):
    pass


class NotFound(AppError):
    pass


class Conflict(AppError):
    pass


class StorageFailure(AppError, OSError):
    pass


class AccessDenied(AppError):
    pass


class IntegrationFailure(AppError):
    pass


class IntegrationTimeout(AppError):
    pass


class Unauthorized(AppError):
    pass


class RateLimited(AppError):
    pass


class Expired(AppError):
    pass


class SizeExceeded(AppError):
    pass


class InvalidContent(AppError):
    pass


class SetupRequired(AppError):
    pass


class UpstreamFailure(AppError):
    pass


class Unavailable(AppError):
    pass
