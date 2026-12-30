"""Compatibility imports for pre-refactoring modules."""

from .core.config import (
    ENV_PATH,
    PERMISSION_MODES,
    ROOT,
    Config,
    _roots,
    allowed_roots,
    load_config,
    load_environment,
    norm_path,
    path_in_roots,
)

__all__ = [
    "ENV_PATH",
    "PERMISSION_MODES",
    "ROOT",
    "Config",
    "_roots",
    "allowed_roots",
    "load_config",
    "load_environment",
    "norm_path",
    "path_in_roots",
]
