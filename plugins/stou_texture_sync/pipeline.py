"""Host-independent export validation, publication, scheduling and diagnostics."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

from .config import SyncConfig
from .export_plan import ValidationOutcome, validate_export
from .image_validation import validate_images
from .naming import udim_to_uv
from .publish import BatchResult, publish_batch, recovery_path
from .sync_log import SyncLogWriter
from .scheduler import WHOLE, Batch, Scheduler
from .target_lock import TargetLock

STATUS_TEXT = {
    "idle": "空闲", "unconfigured": "未配置", "waiting_idle": "等待修改结束",
    "host_busy": "Painter 正忙",
    "pending": "待同步", "exporting": "导出中", "publishing": "发布中",
    "file_published": "文件已发布", "partial_publication": "部分发布",
    "failed": "失败", "paused": "已暂停", "target_locked": "目标目录被占用",
    "stale_before_publish": "批次已取消", "stale_during_publish": "批次已取消",
    "stopped": "已停止",
}


def format_status(state: str, reason: str | None = None) -> str:
    text = STATUS_TEXT.get(state, state)
    return f"{text}：{reason}" if reason else text


def build_export_configs(config: SyncConfig, batch: Batch, preset_url: str, stage_dir: str,
                         available_tiles: dict[str, list[tuple[int, int]]]) -> list[dict]:
    scope = dict.fromkeys(config.texture_sets, WHOLE) if batch.full else batch.scope
    entries = []
    parameters = [{"parameters": {"paddingAlgorithm": "infinite", "sizeLog2": config.size_log2}}]
    for name, tiles in sorted(scope.items()):
        binding = config.texture_sets.get(name)
        if binding is None or not binding.enabled or tiles == set():
            continue
        if name not in available_tiles:
            raise ValueError(f"工程中找不到 Texture Set：{name}")
        entry = {"rootPath": name}
        if tiles is not WHOLE:
            entry["filter"] = {"uvTiles": [list(tile) for tile in sorted(tiles)]}
        entries.append(entry)
        if binding.size_log2 is not None:
            parameters.append({"filter": {"dataPaths": [name]},
                               "parameters": {"sizeLog2": binding.size_log2}})
        available = set(available_tiles[name])
        selected = available if tiles is WHOLE else tiles & available
        for udim, size in sorted(binding.tile_size_log2.items()):
            tile = udim_to_uv(udim)
            if tile in selected:
                parameters.append({"filter": {"dataPaths": [name], "uvTiles": [list(tile)]},
                                   "parameters": {"sizeLog2": size}})
    if not entries:
        return []
    return [{"exportShaderParams": False, "exportPath": stage_dir,
             "defaultExportPreset": preset_url, "exportList": entries,
             "exportParameters": parameters}]


@dataclass
class _PublishCompletion:
    batch: Batch
    result: BatchResult
    elapsed_s: float
    cancelled: bool
    validate_s: float
    invalid: bool


class PublishWorker:
    """Run at most one file publication on a background thread."""

    def __init__(self, config: SyncConfig, *, replace=None):
        self.config = config
        self._replace = replace
        self._results: queue.Queue[_PublishCompletion] = queue.Queue()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False

    def submit(self, batch: Batch, staged: dict[str, str], expected_sizes) -> None:
        if self._closed or self._thread is not None:
            raise RuntimeError("publication worker is busy or closed")
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(batch, staged, expected_sizes, self._cancel),
                                        name="StoUTextureSync publish", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            self._thread = None
            raise

    def _run(self, batch: Batch, staged: dict[str, str], sizes, cancel: threading.Event) -> None:
        start = time.perf_counter()
        checked = None
        try:
            digests = validate_images(staged, sizes, lambda: not cancel.is_set())
            checked = time.perf_counter()
            result = publish_batch(
                batch.number, staged, self.config.target_dir, validated_shas=digests,
                recovery=recovery_path(self.config, batch.project_id), full=batch.full,
                is_current=lambda: not cancel.is_set(), wait_fn=cancel.wait,
                lock=TargetLock(self.config.target_dir), retries=self.config.publish_retries,
                delay=self.config.publish_retry_delay_s,
                **({"replace": self._replace} if self._replace is not None else {}),
            )
        except Exception as exc:
            result = BatchResult(batch.number, error=str(exc))
        end = time.perf_counter()
        self._results.put(_PublishCompletion(batch, result, end - (checked or end),
                                             cancel.is_set(), (checked or end) - start, checked is None))

    def cancel(self) -> None:
        self._cancel.set()

    def poll(self) -> _PublishCompletion | None:
        try:
            result = self._results.get_nowait()
        except queue.Empty:
            return None
        # The result is queued after all file operations and lock cleanup.
        self._thread = None
        return result

    def shutdown(self, timeout=5.0) -> bool:
        self._closed = True
        self.cancel()
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()


@dataclass
class _BatchMetrics:
    first_change_wall: float | None
    last_change_wall: float | None
    start_wall: float
    list_s: float | None = None
    export_s: float | None = None
    validate_s: float | None = None
    stall_ms: float | None = None
    not_written: list[str] = field(default_factory=list)
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)
    publishing: bool = False


class SyncEngine:
    """Coordinate one project and one batch from the host's main thread."""

    def __init__(self, config: SyncConfig, scheduler: Scheduler | None = None,
                 worker: PublishWorker | None = None, log_writer: SyncLogWriter | None = None,
                 on_status_changed=None):
        self.config = config
        self.scheduler = scheduler if scheduler is not None else Scheduler(config.debounce_s, config.enabled)
        self.worker = worker if worker is not None else PublishWorker(config)
        self.log_writer = log_writer if log_writer is not None else SyncLogWriter(config.log_path, config.sample_name)
        self.on_status_changed = on_status_changed
        self.state = "idle"
        self.status_text = format_status(self.state)
        self._closed = False
        self._pending_first: float | None = None
        self._pending_last: float | None = None
        self._metrics: _BatchMetrics | None = None
        self._log_warning: str | None = None
        self.last_result: BatchResult | None = None

    def _set_status(self, state: str, reason: str | None = None) -> None:
        status = format_status(state, reason)
        if self._log_warning:
            status = f"{status}。{self._log_warning}"
        if (state, status) != (self.state, self.status_text):
            self.state, self.status_text = state, status
            if self.on_status_changed is not None:
                self.on_status_changed(state, status)

    def _show_pending(self) -> None:
        reason = self.scheduler.paused_reason
        if reason is not None:
            recovery = ("请执行完整同步以恢复" if self.scheduler.requires_full_recovery
                        else "请执行立即同步重试")
            self._set_status("paused", f"{reason}。{recovery}")
        elif self.scheduler.has_pending():
            self._set_status("waiting_idle" if self.scheduler.enabled else "pending")
        else:
            self._set_status("idle")

    def record_texture_change(self, texture_set, tile, now_mono, now_wall) -> bool:
        binding = self.config.texture_sets.get(texture_set)
        if self._closed or binding is None or not binding.enabled:
            return False
        accepted = self.scheduler.record(texture_set, tile, now_mono)
        if accepted:
            if self._pending_first is None or now_wall < self._pending_first:
                self._pending_first = now_wall
            if self._pending_last is None or now_wall > self._pending_last:
                self._pending_last = now_wall
            if self.scheduler.running_batch() is None and self.scheduler.paused_reason is None:
                self._show_pending()
        return accepted

    def on_project_changed(self, project_id: str | None) -> None:
        if not self._closed and self.scheduler.set_project(project_id):
            self.worker.cancel()
            self._log_warning = None
            self._pending_first = self._pending_last = None
            if project_id and recovery_path(self.config, project_id).exists():
                self.scheduler.requires_full_recovery = True
                self.scheduler.paused_reason = "上次文件发布未完成"
            self._show_pending()

    def on_project_closed(self) -> None:
        self.on_project_changed(None)

    def set_realtime_enabled(self, enabled: bool) -> bool:
        batch = self.scheduler.running_batch()
        current = batch is not None and self.scheduler.is_current(batch)
        if self._closed or not self.scheduler.set_enabled(enabled):
            return False
        if not enabled:
            self._pending_first = self._pending_last = None
        if current and batch.trigger == "auto" and not enabled:
            self.worker.cancel()
            self._show_pending()
        elif not current:
            self._show_pending()
        return True

    def _request(self, request) -> tuple[bool, str | None]:
        if self._closed:
            return False, "同步已停止"
        accepted, reason = request()
        if self.scheduler.running_batch() is None:
            if accepted:
                self._set_status("pending")
            elif self.scheduler.paused_reason is not None:
                self._show_pending()
            else:
                self._set_status("idle", reason)
        return accepted, reason

    def request_immediate_sync(self):
        return self._request(self.scheduler.request_immediate)

    def request_full_sync(self):
        return self._request(self.scheduler.request_full)

    def begin_next_batch(self, now_mono) -> Batch | None:
        if self._closed:
            return None
        batch = self.scheduler.next_batch(now_mono)
        if batch is not None:
            self._metrics = _BatchMetrics(self._pending_first, self._pending_last, time.time())
            self._log_warning = None
            self._pending_first = self._pending_last = None
            self._set_status("exporting")
        return batch

    def submit_export_result(self, batch, *, plan, stage_dir, export_status, export_message,
                             actual_textures, list_s, export_s, stall_ms, start_wall) -> ValidationOutcome | None:
        metrics = self._metrics
        if (self._closed or self.scheduler.running_batch() is not batch
                or metrics is None or metrics.publishing):
            return None
        metrics.start_wall = start_wall
        metrics.list_s, metrics.export_s, metrics.stall_ms = list_s, export_s, stall_ms
        metrics.sizes = {o.final_name: o.size for o in plan.values() if not o.optional}
        if not self.scheduler.is_current(batch):
            self._complete(batch, "stale_before_publish")
            return None
        start = time.perf_counter()
        outcome = validate_export(plan, stage_dir, export_status, export_message, actual_textures)
        metrics.validate_s = time.perf_counter() - start
        metrics.not_written = outcome.not_written
        state, error = outcome.outcome, outcome.error
        if state == "ready":
            metrics.sizes.update((o.final_name, o.size) for o in plan.values()
                                 if o.optional and o.final_name in outcome.staged)
            try:
                self.worker.submit(batch, outcome.staged, metrics.sizes)
            except (OSError, RuntimeError) as exc:
                state, error = "failed", str(exc)
            else:
                metrics.publishing = True
        submit_ms = (time.perf_counter() - start) * 1000
        metrics.stall_ms = round(max(stall_ms or 0, submit_ms), 3)
        if metrics.publishing:
            self._set_status("publishing")
        else:
            self._complete(batch, state, error=error)
        return outcome

    def poll_publish_result(self) -> BatchResult | None:
        completion = self.worker.poll()
        if completion is None:
            return None
        batch, result = completion.batch, completion.result
        self.last_result = result
        if self._metrics is not None:
            self._metrics.validate_s += completion.validate_s
        state = "invalid_images" if completion.invalid else result.state
        # Cancellation cannot undo files that were already replaced.
        if state != "partial_publication" and (completion.cancelled or not self.scheduler.is_current(batch)):
            state = "stale_during_publish"
        self._complete(batch, state, result=result, publish_s=completion.elapsed_s, error=result.error)
        return result

    def _restore_change_times(self, metrics: _BatchMetrics | None) -> None:
        if metrics is None:
            return
        if metrics.first_change_wall is not None:
            self._pending_first = (min(self._pending_first, metrics.first_change_wall)
                                   if self._pending_first is not None else metrics.first_change_wall)
        if metrics.last_change_wall is not None:
            self._pending_last = (max(self._pending_last, metrics.last_change_wall)
                                  if self._pending_last is not None else metrics.last_change_wall)

    def _complete(self, batch, outcome, *, result=None, publish_s=None, error="") -> None:
        current = self.scheduler.is_current(batch)
        metrics, self._metrics = self._metrics, None
        files = result.files if result is not None else []
        published_wall = max((file.published_at for file in files if file.status == "published"),
                             default=None)
        stale = outcome in ("stale_before_publish", "stale_during_publish")
        failed = outcome != "file_published" and not stale
        reason = {
            "stale_during_publish": "文件发布中断",
            "partial_publication": "部分文件已发布",
            "target_locked": "目标目录被占用，请等待其他写入方释放目标目录",
            "export_not_success": "Painter 导出未成功，请检查预设和工程状态",
            "unexpected_outputs": "导出文件与计划不符，请检查预设",
            "missing_outputs": "导出清单不完整",
            "invalid_images": "暂存贴图校验失败",
            "naming_error": "文件命名或 Tile 映射无效，请修正配置",
        }.get(outcome, "文件发布失败，请检查目标目录和写入权限")
        if failed:
            failures = [f"{f.name}：{f.error}" for f in files if f.status == "failed"]
            detail = "、".join(failures) or error
            if detail:
                reason = f"{reason}。{detail}"
        require_full = outcome == "partial_publication" or bool(result and result.recovery_required)
        if failed and current and not batch.full and not require_full:
            self._restore_change_times(metrics)
        self.scheduler.finish(batch, failed=failed or stale, pause_reason=reason,
                              require_full_recovery=require_full)
        warning = None
        if metrics is not None:
            warning = self._write_batch(batch, metrics, outcome, publish_s, files, published_wall)
        if not self.scheduler.is_same_project(batch):
            return
        self._log_warning = warning
        if outcome == "file_published" and current:
            note = None if published_wall else "没有需要发布的文件"
            self._set_status("file_published" if published_wall else "idle", note)
            if not self.scheduler.has_pending():
                return
        self._show_pending()

    def _write_batch(self, batch, metrics, outcome, publish_s, files, published_wall) -> str | None:
        scope = (dict.fromkeys(name for name, spec in self.config.texture_sets.items() if spec.enabled)
                 if batch.full else batch.scope)
        last = metrics.last_change_wall
        try:
            self.log_writer.write(
                "batch", batch=batch.number, generation=batch.generation, trigger=batch.trigger,
                full=batch.full, scope={k: "whole" if v is WHOLE else sorted(v) for k, v in scope.items()},
                outcome=outcome, expected_count=len(metrics.sizes),
                first_change_wall=metrics.first_change_wall, last_change_wall=last,
                start_wall=metrics.start_wall, published_wall=published_wall,
                wait_after_last_change_s=metrics.start_wall - last if last is not None else None,
                list_s=metrics.list_s, export_s=metrics.export_s, validate_s=metrics.validate_s,
                publish_s=publish_s, sp_side_s=(published_wall or time.time()) - last if last is not None else None,
                stall_ms=metrics.stall_ms, not_written=metrics.not_written,
                files=[{"name": file.name, "status": file.status, "sha": file.sha,
                        "attempts": file.attempts, "size_bytes": file.size_bytes,
                        "width": metrics.sizes[file.name][0], "height": metrics.sizes[file.name][1],
                        "published_at": file.published_at if file.status == "published" else None}
                       for file in files],
            )
        except (OSError, ValueError) as exc:
            return f"无法写入诊断日志 ({type(exc).__name__})"
        return None

    def close(self) -> bool:
        if not self._closed:
            self._closed = True
            self.scheduler.invalidate_project()
            self._log_warning = None
            self._pending_first = self._pending_last = None
        stopped = self.worker.shutdown()
        if stopped:
            completion = self.poll_publish_result()
            if completion is None and self.scheduler.running_batch() is not None:
                self._complete(self.scheduler.running_batch(), "stale_before_publish")
        self._set_status("stopped", None if stopped else "后台发布线程仍在退出")
        return stopped
