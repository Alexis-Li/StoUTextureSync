"""Painter 11.0 adapter. Painter and Qt calls stay on the main thread."""

from __future__ import annotations

import datetime
import logging
import math
import tempfile
import time
from pathlib import Path

import substance_painter as sp
import substance_painter.event
import substance_painter.export
import substance_painter.project
import substance_painter.textureset
import substance_painter.ui
from PySide6 import QtCore

from .config import ConfigError, SyncConfig, bind_project, project_file
from .export_plan import build_plan, check_listing, select_batch
from .naming import NamingError, uv_to_udim
from .panel import SyncPanel
from .pipeline import SyncEngine, build_export_configs, format_status
from .publish import clear_stage_dir, prepare_stage_dir
from .scheduler import Batch, Scheduler

_LOG = logging.getLogger(__name__)


def optional_indices(texture_set, maps):
    """Painter can omit a pure Emissive or baked ID output if its sole input is absent."""
    optional = set()
    for index, output in enumerate(maps):
        sources = {(channel.get("srcMapType"), channel.get("srcMapName"))
                   for channel in output.get("channels", ())}
        if sources == {("documentMap", "emissive")}:
            stacks = texture_set.all_stacks()
            if stacks and all(sp.textureset.ChannelType.Emissive not in stack.all_channels()
                              for stack in stacks):
                optional.add(index)
        elif sources == {("meshMap", "id")}:
            if not texture_set.get_mesh_map_resource(sp.textureset.MeshMapUsage.ID):
                optional.add(index)
    return optional


class PainterSyncController(QtCore.QObject):
    def __init__(self, config: SyncConfig | None, *, config_path: Path | None = None,
                 config_error: str | None = None):
        super().__init__()
        self.config = config
        self.config_path = config_path
        self.panel = SyncPanel()
        self.engine = None
        self.dock = None
        self._closed = False
        self._handlers = []
        self._qt_connections = []
        self._previous_throttle = None
        self._stage_root = None
        self._in_export_call = False
        self._pending_submission = None
        self._export_gap = 0.0
        self._last_beat = time.perf_counter()
        self._idle_until = None
        self._idle_samples = None
        # Per stack and tile: first and last event clocks until the next tick.
        self._changes = {}
        self._project_block = None
        self._save_phase = None
        self._cancelled_for_save = False
        self._panel_state = None
        self._busy = True
        self._status = format_status("unconfigured", config_error)
        if config is not None:
            # A saved setting cannot start automatic publication after opening a project.
            self.engine = SyncEngine(config, scheduler=Scheduler(config.debounce_s),
                                     on_status_changed=self._on_status)
            self._status = self.engine.status_text
        self._tick_timer = QtCore.QTimer(self)
        self._tick_timer.setInterval(50)
        self._tick_timer.setSingleShot(True)
        self._heartbeat_timer = QtCore.QTimer(self)
        self._heartbeat_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self._heartbeat_timer.setInterval(10)
        try:
            self._render()
            self.dock = sp.ui.add_dock_widget(self.panel)
            if config is not None:
                self._connect()
                self._schedule()
        except BaseException:
            self.close()
            raise

    def _connect(self) -> None:
        event = sp.event
        for event_type, handler in (
            (event.TextureStateEvent, self._on_texture),
            (event.ProjectAboutToClose, self._on_project_left),
            (event.ProjectClosed, self._on_project_left),
            (event.ProjectEditionLeft, self._on_project_left),
            (event.ProjectOpened, self._on_project_opened),
            (event.ProjectCreated, self._on_project_opened),
            (event.ProjectEditionEntered, self._on_project_ready),
            (event.ProjectAboutToSave, self._on_before_save),
            (event.ProjectSaved, self._on_project_saved),
            (event.BusyStatusChanged, self._on_busy),
        ):
            event.DISPATCHER.connect(event_type, handler)
            self._handlers.append((event_type, handler))
        for signal, slot in (
            (self.panel.realtime_toggled, self.set_realtime_enabled),
            (self.panel.immediate_requested, self.request_immediate_sync),
            (self.panel.full_requested, self.request_full_sync),
            (self._tick_timer.timeout, self._tick),
            (self._heartbeat_timer.timeout, self._heartbeat),
        ):
            signal.connect(slot)
            self._qt_connections.append((signal, slot))

    def _apply_throttle(self, enabled: bool) -> None:
        event = sp.event.TextureStateEvent
        if enabled and self.config.throttle_ms is not None and self._previous_throttle is None:
            previous = event.cache_key_invalidation_throttling_period()
            event.set_cache_key_invalidation_throttling_period(
                datetime.timedelta(milliseconds=self.config.throttle_ms))
            self._previous_throttle = previous
        elif not enabled and self._previous_throttle is not None:
            applied = datetime.timedelta(milliseconds=self.config.throttle_ms)
            if event.cache_key_invalidation_throttling_period() == applied:
                event.set_cache_key_invalidation_throttling_period(self._previous_throttle)
            self._previous_throttle = None

    def _schedule(self) -> None:
        if not self._closed and not self._tick_timer.isActive():
            self._tick_timer.start()

    def _render(self, status=None) -> None:
        if self._closed:
            return
        bound = self.engine is not None and self.engine.scheduler.project_id is not None
        enabled = bound and self.engine.scheduler.enabled
        state = bound, enabled, status or self._status
        if state != self._panel_state:
            self.panel.set_configured(bound)
            self.panel.set_realtime_checked(enabled)
            self.panel.set_status(state[2])
            self._panel_state = state

    def _on_texture(self, event) -> None:
        if self._closed or self._project_block or not self.config.project_uuid:
            return
        indices = tuple(event.tile_indices or ())
        tile = indices if len(indices) == 2 and all(type(i) is int and i >= 0 for i in indices) else None
        mono, wall = time.perf_counter(), time.time()
        key = (event.stack_id, tile)
        first = self._changes.get(key, (wall, mono, wall))[0]
        self._changes[key] = first, mono, wall
        self._schedule()

    def _invalidate(self) -> None:
        self._save_phase = None
        self._cancelled_for_save = False
        self._changes.clear()
        self.engine.on_project_closed()
        self.engine.set_realtime_enabled(False)

    def _on_project_left(self, _event) -> None:
        self._project_block = "请打开可编辑的 Painter 工程"
        self._invalidate()
        self._schedule()

    def _on_project_opened(self, event) -> None:
        self._invalidate()
        self._on_project_ready(event)

    def _on_before_save(self, event) -> None:
        # Save As and Save a Copy announce the destination, not the resulting
        # project. Painter can lock project queries until after ProjectSaved.
        if self._save_phase == "saving":
            # A preceding save did not confirm success. Rebind with real-time off.
            self._invalidate()
        self._save_phase = "saving"
        if self.config.project_path and Path(event.file_path or "") != Path(self.config.project_path):
            self._cancel_for_save()
        self._schedule()

    def _cancel_for_save(self) -> None:
        scheduler = self.engine.scheduler
        batch = scheduler.running_batch()
        if batch is None or not scheduler.is_current(batch):
            return
        self.engine.worker.cancel()
        scheduler.generation += 1
        self._cancelled_for_save = True
        # Re-export the interrupted scope only after checking the saved project.
        # Do not fabricate a new texture event timestamp for the measurement log.
        scope = ({name: None for name, binding in self.config.texture_sets.items() if binding.enabled}
                 if batch.full else batch.scope)
        for name, tiles in scope.items():
            for tile in tiles or (None,):
                scheduler.record(name, tile, time.perf_counter())

    def _on_project_saved(self, _event) -> None:
        self._save_phase = "saved"
        self._status = self.engine.status_text
        self._schedule()

    def _on_project_ready(self, _event) -> None:
        self._project_block = None
        self._schedule()

    def _on_busy(self, event) -> None:
        self._busy = event.busy
        if not self._busy:
            self._schedule()

    def _current_project(self) -> tuple[str, Path]:
        if self._save_phase == "saving":
            raise ConfigError("请等待保存完成")
        if self._project_block:
            raise ConfigError(self._project_block)
        if not sp.project.is_open() or not sp.project.is_in_edition_state():
            raise ConfigError("请打开可编辑的 Painter 工程")
        saved_path = sp.project.file_path()
        path = project_file(saved_path) if saved_path else None
        if path is None or not path.is_file():
            raise ConfigError("请先保存 Painter 工程")
        project_uuid = sp.project.get_uuid()
        if not project_uuid:
            raise ConfigError("无法识别 Painter 工程")
        return str(project_uuid), path

    def bind_current_project(self) -> SyncConfig:
        if self._closed or self.config is None or self.config_path is None:
            raise ConfigError("请先加载配置文件")
        project_uuid, path = self._current_project()
        bound = bind_project(self.config_path, self.config, project_uuid, path)
        self.config.project_uuid = bound.project_uuid
        self.config.project_path = bound.project_path
        self.config.enabled = bound.enabled
        self._refresh_project()
        self._render()
        return self.config

    def _refresh_project(self) -> bool:
        if self._save_phase == "saving":
            self._status = "等待保存或另存完成。若保存失败，请原地保存或重载插件"
            return False
        try:
            project_uuid, path = self._current_project()
            if not self.config.project_uuid:
                raise ConfigError("请核对输出目录并绑定当前工程")
            if project_uuid != self.config.project_uuid or path != Path(self.config.project_path):
                raise ConfigError("配置与当前工程不匹配，请重新选择配置")
        except Exception as exc:
            # A save lock can outlast several checks, including manual requests.
            # Retry once, then wait for another host event or user action.
            if self._save_phase in ("saved", "locked") and not isinstance(exc, ConfigError):
                self._cancel_for_save()
                if self._save_phase == "saved":
                    self._schedule()
                self._save_phase = "locked"
                self._status = "同步已暂停。保存后暂时无法核对工程，请等待解锁或点击同步重试"
                return False
            # Painter may raise ProjectError while switching or leaving edition.
            self._invalidate()
            self._apply_throttle(False)
            self._status = format_status("unconfigured", str(exc))
            return False
        if self._save_phase:
            self._save_phase = None
            self._status = self.engine.status_text
        if self.engine.scheduler.project_id is None:
            self.engine.on_project_changed(project_uuid)
            self._status = self.engine.status_text
            self._busy = sp.project.is_busy()
        if not self.engine.scheduler.enabled:
            self._apply_throttle(False)
        return True

    def _drain_changes(self) -> None:
        if self.engine.scheduler.project_id is None or not self._changes:
            return
        changes, self._changes = self._changes, {}
        stacks = {}
        # Preserve the latest debounce timestamp even when the same key recurs.
        for (stack_id, tile), (first, mono, last) in sorted(changes.items(), key=lambda item: item[1][1]):
            if stack_id not in stacks:
                try:
                    texture_set = sp.textureset.Stack(stack_id=stack_id).material()
                    # Painter 11 returns a CallableValue wrapper, not a plain string.
                    stacks[stack_id] = str(texture_set.name()), texture_set.has_uv_tiles()
                except (ValueError, RuntimeError):
                    # A removed stack can no longer identify its Texture Set.
                    stacks[stack_id] = None
            binding = stacks[stack_id]
            if binding is None:
                scope = [(name, None) for name in self.config.texture_sets]
            else:
                name, has_tiles = binding
                scope = [(name, tile if has_tiles else None)]
            for name, changed_tile in scope:
                self.engine.record_texture_change(name, changed_tile, mono, first)
                if first != last:
                    self.engine.record_texture_change(name, changed_tile, mono, last)

    def _on_status(self, _state, text) -> None:
        # A cancelled worker may finish while the project is still locked.
        if self._save_phase != "locked":
            self._status = text

    def set_realtime_enabled(self, enabled: bool) -> None:
        if self._closed or self.engine is None:
            return
        if enabled and not self._refresh_project():
            self._panel_state = None  # Undo a rejected checkbox click even if status is unchanged.
            self._render()
            return
        if not enabled and self.engine.set_realtime_enabled(False):
            self._changes.clear()
        try:
            self._apply_throttle(enabled)
        except (ValueError, RuntimeError, OverflowError):
            self._status = format_status("failed", "无法设置 Painter 事件节流")
        else:
            if enabled:
                self.engine.set_realtime_enabled(True)
        self._render()
        if self.engine.scheduler.has_pending():
            self._schedule()

    def _manual_request(self, full: bool):
        if self._closed or self.engine is None:
            return False, "未配置同步"
        if not self._refresh_project():
            self._render()
            return False, self._status
        self._drain_changes()
        request = self.engine.request_full_sync if full else self.engine.request_immediate_sync
        result = request()
        self._render()
        if result[0]:
            self._schedule()
        return result

    def request_immediate_sync(self):
        return self._manual_request(full=False)

    def request_full_sync(self):
        return self._manual_request(full=True)

    def _tick(self) -> None:
        if self._closed or self._in_export_call or self._pending_submission is not None:
            return
        ready = self._refresh_project()
        result = self.engine.poll_publish_result()
        if self._cancelled_for_save and self.engine.scheduler.running_batch() is None:
            self._cancelled_for_save = False
            if result and (result.recovery_required or result.state == "partial_publication"):
                # The old generation can no longer publish, but earlier replaces stand.
                scheduler = self.engine.scheduler
                scheduler.requires_full_recovery = True
                scheduler.paused_reason = "保存前的文件发布未完成"
            self.engine._show_pending()
        if self.engine.scheduler.running_batch() is not None:
            self._schedule()
        if not ready:
            self._render()
            return
        self._drain_changes()
        if self._busy or not sp.project.is_in_edition_state() or sp.project.is_busy():
            if self.engine.scheduler.has_pending() and not self.engine.scheduler.paused_reason:
                self._render(format_status("pending", format_status("host_busy")))
            else:
                self._render()
            return
        self._render()
        if self._idle_until is not None:
            return
        batch = self.engine.begin_next_batch(time.perf_counter())
        if batch is not None:
            self._render()
            self._run_export(batch)
        elif (self.engine.scheduler.enabled and self.engine.scheduler.has_pending()
              and not self.engine.scheduler.paused_reason):
            self._schedule()

    def _heartbeat(self) -> None:
        now = time.perf_counter()
        gap = (now - self._last_beat) * 1000
        self._last_beat = now
        export_active = self._in_export_call or self._pending_submission is not None
        if export_active:
            self._export_gap = max(self._export_gap, gap)
        if self._idle_until is not None and self._idle_samples is not None:
            if (not self._busy and not export_active and not self._changes
                    and self.engine.scheduler.running_batch() is None):
                self._idle_samples.append(gap)
            if now >= self._idle_until:
                self._idle_until = None
                self._heartbeat_timer.stop()
                self._schedule()
                try:
                    self.engine.log_writer.write("idle", stall_ms=self._idle_samples)
                except OSError:
                    self._render(format_status("failed", "无法写入空闲基线日志"))

    def measure_idle_baseline(self, duration_s: float) -> list[float]:
        """Collect 10 ms heartbeat gaps and log them asynchronously."""
        if self._closed or self.engine is None:
            raise RuntimeError("sync is not configured")
        if not math.isfinite(duration_s) or duration_s <= 0:
            raise ValueError("duration_s must be finite and positive")
        if self._idle_until is not None or self.engine.scheduler.running_batch() is not None:
            raise RuntimeError("another measurement or sync is running")
        self._idle_samples = []
        self._last_beat = time.perf_counter()
        self._idle_until = self._last_beat + duration_s
        self._heartbeat_timer.start()
        return self._idle_samples

    def _resolve_preset(self, config):
        presets = sp.export.list_resource_export_presets()
        if config.preset_url is not None:
            matches = [preset for preset in presets if preset.resource_id.url() == config.preset_url]
        else:
            matches = [preset for preset in presets if preset.resource_id.name == config.preset]
        if len(matches) != 1:
            raise LookupError("找不到唯一的导出预设，请检查 preset 或 preset_url")
        preset = matches[0]
        return preset.resource_id.url(), preset.list_output_maps()

    def _plan(self, config, stage):
        """Use Painter's actual preset and complete project list for preview and export."""
        url, maps = self._resolve_preset(config)
        tiles, resolutions, optional = {}, {}, {}
        for ts in sp.textureset.all_texture_sets():
            name = str(ts.name())
            if name not in config.texture_sets or not config.texture_sets[name].enabled:
                continue
            members = ts.all_uv_tiles() if ts.has_uv_tiles() else []
            tiles[name] = [(tile.u, tile.v) for tile in members]
            for member in members or [ts]:
                key = uv_to_udim(member.u, member.v) if members else None
                size = member.get_resolution()
                resolutions[name, key] = size.width, size.height
            optional[name] = optional_indices(ts, maps)
        full = Batch(0, 0, None, {}, full=True, trigger="full")
        configs = build_export_configs(config, full, url, stage, tiles)
        if not configs:
            raise ConfigError("至少启用一个 Texture Set")
        listing = sp.export.list_project_textures(configs[0])
        plan = build_plan(config, [m["fileName"] for m in maps], stage, listing, tiles,
                          resolutions=resolutions, optional_outputs=optional)
        return plan, configs[0], tiles

    def preview(self, config=None):
        self._current_project()
        config = config or self.config
        if not config or self._in_export_call:
            raise ConfigError("请先完成同步配置并等待当前导出结束")
        with tempfile.TemporaryDirectory(prefix="stou-preview-") as stage:
            plan, _, _ = self._plan(config, stage)
            return {path.name: output for (path, _), output in plan.items()}


    def _run_export(self, batch) -> None:
        self._in_export_call = True
        self._export_gap = 0.0
        start_wall = time.time()
        self._last_beat = time.perf_counter()
        self._heartbeat_timer.start()
        payload = dict(plan={}, stage_dir="", export_status="Success", export_message="",
                       actual_textures={}, list_s=0.0, export_s=0.0, start_wall=start_wall)
        try:
            if self._stage_root is None:
                root = Path(self.config.stage_dir)
                root.mkdir(parents=True, exist_ok=True)
                self._stage_root = tempfile.mkdtemp(prefix="painter-", dir=root)
            stage = payload["stage_dir"] = prepare_stage_dir(self._stage_root)
            started = time.perf_counter()
            try:
                plan, export_config, tiles = self._plan(self.config, stage)
                payload["plan"] = select_batch(plan, batch)
                if not batch.full:
                    url = export_config["defaultExportPreset"]
                    (export_config,) = build_export_configs(self.config, batch, url, stage, tiles)
                    listing = sp.export.list_project_textures(export_config)
                    check_listing(stage, listing, payload["plan"])
            finally:
                payload["list_s"] = time.perf_counter() - started
            if self.engine.scheduler.is_current(batch):
                started = time.perf_counter()
                try:
                    result = sp.export.export_project_textures(export_config)
                finally:
                    payload["export_s"] = time.perf_counter() - started
                payload.update(export_status=result.status.name, export_message=result.message,
                               actual_textures=result.textures)
        except NamingError as exc:
            payload.update(export_status="NamingError", export_message=str(exc))
        except Exception as exc:
            payload["export_status"] = "Error"
            payload["export_message"] = str(exc)
        finally:
            self._in_export_call = False
            if self._closed:
                self.close()
        if self._closed:
            return
        self._pending_submission = batch, payload
        # Deliver queued project and switch events before testing batch validity.
        self._drain_ui_events()
        self._heartbeat_timer.stop()
        submission, self._pending_submission = self._pending_submission, None
        if submission is not None:
            self._submit_export(*submission)

    def _drain_ui_events(self) -> None:
        QtCore.QCoreApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents)

    def _submit_export(self, batch, payload) -> None:
        gap = (time.perf_counter() - self._last_beat) * 1000
        if self._save_phase == "saving":
            self._cancel_for_save()
        self._refresh_project()
        self.engine.submit_export_result(batch, **payload, stall_ms=round(max(gap, self._export_gap), 3))
        if not self._closed:
            self._render()
            self._schedule()

    def _clear_staging(self) -> None:
        if self._stage_root is not None:
            try:
                clear_stage_dir(self._stage_root)
                Path(self._stage_root).rmdir()
            except FileNotFoundError:
                pass
            except (OSError, RuntimeError):
                _LOG.warning("Staging changed or is busy. Left remaining files intact.")
            self._stage_root = None

    def close(self) -> bool:
        if not self._closed:
            self._closed = True
            self._tick_timer.stop()
            self._heartbeat_timer.stop()
            for signal, slot in reversed(self._qt_connections):
                signal.disconnect(slot)
            self._qt_connections.clear()
            for event_type, handler in reversed(self._handlers):
                try:
                    sp.event.DISPATCHER.disconnect(event_type, handler)
                except (RuntimeError, ValueError):
                    _LOG.exception("Could not disconnect Painter event %s", event_type.__name__)
            self._handlers.clear()
            self._changes.clear()
            self._pending_submission = None
            self._idle_until = None
        stopped = self.engine is None or self.engine.close()
        try:
            self._apply_throttle(False)
        finally:
            if self.dock is not None:
                sp.ui.delete_ui_element(self.dock)
                self.dock = None
        if stopped and not self._in_export_call:
            self._clear_staging()
        return stopped and not self._in_export_call
