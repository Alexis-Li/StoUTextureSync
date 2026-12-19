"""Painter-side measurements in a marked, disposable copy of a saved project.

Use an otherwise empty Painter session with the packaged plug-in on sys.path.
Every method runs on Painter's main thread. Wait for the host to become idle
between commands. This probe does not save or close a Painter project.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import substance_painter as sp
import substance_painter.colormanagement
import substance_painter.export
import substance_painter.layerstack
import substance_painter.project
import substance_painter.textureset

import stou_texture_sync as sync


def write_private(path, value):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)


class Trial:
    """The host session and this run directory must both belong to the probe."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        marker = self.root / ".stou-observer"
        if not marker.is_file() or marker.is_symlink() or self.root == self.root.parent:
            raise ValueError("Use a marked run directory")
        self.project = self.root / "sample.spp"
        self.source = self.root / "src"
        self.stage = self.root / "stage"
        for path in (self.project, self.source, self.stage):
            if path.resolve() != path or path.is_symlink():
                raise ValueError("Test paths must stay in this run")
        if not self.project.is_file() or self.project.stat().st_nlink != 1:
            raise ValueError("Use a regular, independent sample.spp copy")
        self.check_project()
        if sync.get_controller() is not None:
            raise RuntimeError("Disable any active sync session first")
        self.source.mkdir(exist_ok=True)
        self.controller = None
        self.fill = None
        self.pending_edit = None
        self._timer = None

    def check_project(self):
        if (not sp.project.is_open() or not sp.project.is_in_edition_state()
                or sp.project.is_busy() or not sp.project.file_path()
                or Path(sp.project.file_path()).resolve() != self.project):
            raise RuntimeError("Wait for this run's sample.spp to be editable and idle")

    def configure(self, preset, bindings, *, sample="s001", size=10, debounce=1.0, throttle=500):
        self.check_project()
        if self.controller is not None:
            self.idle()
            sync.close_plugin()
        path = self.root / f"test-{time.time_ns()}.json"
        data = dict(preset=preset, target_dir=str(self.source), stage_dir=str(self.stage),
                    texture_sets=bindings, size_log2=size, sample_name=sample,
                    debounce_s=debounce, throttle_ms=throttle)
        write_private(path, data)
        sync.load_config(path)
        sync.start_plugin()
        self.controller = sync.get_controller()
        if self.controller.request_full_sync()[0]:
            raise AssertionError("An unbound configuration accepted a sync")
        sync.bind_current_project()
        if self.controller.panel.is_realtime_checked():
            raise AssertionError("Real-time sync must start off")
        return self.controller.preview()

    def idle(self):
        self.check_project()
        c = self.controller
        if c is None or c is not sync.get_controller() or c.engine.scheduler.running_batch() is not None:
            raise RuntimeError("Wait for the active batch to finish")
        return c

    def prepare_fill(self, name, tiles=()):
        """Select just the affected Tiles and preserve some of each underlying map."""
        c = self.idle()
        c.set_realtime_enabled(False)
        ts = sp.textureset.TextureSet.from_name(name)
        pos = sp.layerstack.InsertPosition.from_textureset_stack(ts.get_stack())
        fill = sp.layerstack.insert_fill(pos)
        channels = sp.textureset.ChannelType
        fill.active_channels = {channels.BaseColor, channels.Roughness, channels.Normal}
        if tiles:
            fill.set_geometry_mask_enabled_uv_tiles([ts.uv_tile(*tile) for tile in tiles])
        for channel in fill.active_channels:
            fill.set_opacity(0.7, channel)
        self.fill = fill
        self._paint(False, False)

    def _paint(self, alternate, color_only):
        color = sp.colormanagement.Color
        channel = sp.textureset.ChannelType
        rgb = (.08, .6, .12) if alternate else (.72, .04, .18)
        self.fill.set_source(channel.BaseColor, color(*rgb))
        if not color_only:
            value = .8 if alternate else .15
            self.fill.set_source(channel.Roughness, color(value, value, value))
            self.fill.set_source(channel.Normal, color(.75 if alternate else .25, .5, .93))

    def change(self, alternate, *, color_only=False, burst=False):
        c = self.idle()
        if (self.fill is None or self.pending_edit or self._timer is not None
                or c._changes or c.engine.scheduler.has_pending()):
            raise RuntimeError("Prepare the fill, run Full sync and wait for a quiet baseline")
        if not c.engine.scheduler.enabled or c.engine.scheduler.paused_reason:
            raise RuntimeError("Enable real-time sync for the test")
        previous = c.engine.last_result
        self.edits = []
        self.before = previous.batch if previous else 0
        if burst:
            from PySide6.QtCore import QTimer
            self._timer = QTimer(c)
            self._timer.timeout.connect(lambda: self._step(c, alternate, color_only))
            self._timer.start(140)
        self._step(c, alternate, color_only)

    def _step(self, c, alternate, color_only):
        try:
            self.check_project()
            if (c is not sync.get_controller() or not c.engine.scheduler.enabled
                    or c.engine.scheduler.paused_reason or Path(c.config.target_dir) != self.source):
                raise RuntimeError("Test binding or real-time state changed")
            self._paint(alternate if len(self.edits) % 2 == 0 else not alternate, color_only)
            self.edits.append(time.time())
        except Exception:
            self._stop_timer()
            raise
        if self._timer is None or len(self.edits) == 21:
            self._stop_timer()
            self.pending_edit = (self.edits[-1], self.before)

    def _stop_timer(self):
        if self._timer is not None:
            self._timer.stop()
            self._timer.deleteLater()
            self._timer = None

    def collect(self):
        """Read back the actual published bytes before the next change."""
        c = self.idle()
        result = c.engine.last_result
        if (not self.pending_edit or not result or result.batch != self.pending_edit[1] + 1
                or c._changes or c.engine.scheduler.has_pending() or c.engine.scheduler.paused_reason):
            raise RuntimeError("No single completed batch for this edit")
        if result.state != "file_published":
            raise RuntimeError("Batch did not publish successfully")
        writer = c.engine.log_writer
        private = dict(session=writer.session, batch=result.batch, edit_end=self.pending_edit[0],
                       edits=self.edits,
                       source_dir=str(self.source), files=[], skipped=[])
        for item in result.files:
            path = self.source / item.name
            if path.resolve().parent != self.source or path.is_symlink():
                raise ValueError("Unexpected test file")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != item.sha:
                raise ValueError("Published version no longer on disk")
            key = "files" if item.status == "published" else "skipped"
            private[key].append(dict(name=writer.file_id(item.name), source=item.name,
                                     sha=item.sha, md5=hashlib.md5(data, usedforsecurity=False).hexdigest()))
        path = self.root / f"private-{writer.session}-{result.batch}.json"
        write_private(path, private)
        self.pending_edit = None
        return path

    def stop(self):
        self._stop_timer()
        self.idle()
        controller = self.controller
        sync.close_plugin()
        if (sync.get_controller() or controller.dock or controller._handlers
                or controller._qt_connections or controller._heartbeat_timer.isActive()
                or controller._tick_timer.isActive()):
            raise AssertionError("The plug-in did not release the session")
        self.controller = None
