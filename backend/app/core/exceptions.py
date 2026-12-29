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
