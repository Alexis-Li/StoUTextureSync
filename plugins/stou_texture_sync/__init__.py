"""Painter lifecycle entry points. The sync core can be imported without Painter."""

import sys
import types
from pathlib import Path

from .config import ConfigError, discover_config_path
from .config import load_config as _read_config

__version__ = "0.0.0"

_STATE = sys.modules.setdefault("_stou_texture_sync_state", types.ModuleType("_stou_texture_sync_state"))


def start_plugin():
    """Register one Painter controller, replacing any registration from a reload."""
    close_plugin()
    path = getattr(_STATE, "config_override", None)
    config = None
    error = None
    try:
        if path is None:
            path = discover_config_path()
        elif not isinstance(path, (str, Path)):
            # Before project binding, reloads retained the entire unbound config.
            raise ConfigError("请重新调用 load_config(path) 加载配置")
        if path is not None:
            config = _read_config(path)
    except ConfigError as exc:
        error = str(exc)
    _start(config, path, error)


def _start(config, path, error=None):
    from .host_painter import PainterSyncController

    _STATE.controller = PainterSyncController(config, config_path=path, config_error=error)


def close_plugin():
    """Disconnect Painter hooks, then stop the current controller."""
    controller = get_controller()
    if controller is not None:
        if not controller.close():
            raise RuntimeError("StoUTextureSync is still stopping")
        _STATE.controller = None


def load_config(path):
    """Load an explicit configuration and apply it if the plug-in is running."""
    path = Path(path).expanduser().absolute()
    config = _read_config(path)
    active = get_controller() is not None
    if active:
        close_plugin()
    _STATE.config_override = path
    if active:
        _start(config, path)
    return config


def bind_current_project():
    """Confirm the loaded settings for the current saved Painter project."""
    controller = get_controller()
    if controller is None:
        raise ConfigError("请先启用同步插件")
    return controller.bind_current_project()


def get_controller():
    return getattr(_STATE, "controller", None)
