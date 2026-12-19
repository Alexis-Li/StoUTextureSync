"""Observe source revisions and the actual level viewport in a disposable StoUProbe.

Create a fresh root, touch .stou-observer inside it, then use M0's ue_make_project.py.
Set STOU_PROBE_{ROOT,PROJECT,SOURCE,LOG,COMMANDS} to absolute paths inside this run.
Start the editor with -ExecCmds="py <this file>". Wait for observer_ready, send
{"cmd":"boards"} once, then wait for the grid and its shaders to settle. M0's set,
save, report and quit commands still work. Reopening uses the same project.
To test manual recovery separately, send {"cmd":"reimport","sources":["A.png"]}
and verify the subsequent report; do not count this as an automatic update.

On a separate Windows Python with Pillow, run capture before starting
the edit and keep it running until the result settles. For a reference, wait
for the confirmed version to settle, issue report, then run capture in a new
directory outside the measurement interval. Run compare with this directory
as --reference, the changed source basenames and the last verified import time.
Without an independent reference, only the time to settle can be estimated.
Keep the raw log and all image samples private. Only publish neutral metrics.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import sys
import time
from pathlib import Path

MARKER_OFFSET = 0.65
PATCH = 64
PROPERTIES = {
    "monitor_content_directories": "bMonitorContentDirectories",
    "auto_reimport_threshold": "AutoReimportThreshold",
    "auto_create_assets": "bAutoCreateAssets",
    "auto_delete_assets": "bAutoDeleteAssets",
    "detect_changes_on_startup": "bDetectChangesOnStartup",
    "prompt_before_auto_importing": "bPromptBeforeAutoImporting",
    "throttle_cpu_when_not_foreground": "bThrottleCPUWhenNotForeground",
}


def _targets(probe):
    loading, perf = probe.settings_objects()
    return {key: (perf if key == "throttle_cpu_when_not_foreground" else loading, native)
            for key, native in PROPERTIES.items()}


def _same_setting(current, value):
    return (type(current) in (int, float, bool)
            and math.isclose(current, value, abs_tol=1e-6))


def restore_settings(probe, applied):
    """Revert only values still owned by this run. Keep failed restores for retry."""
    targets = _targets(probe)
    errors = {}
    for key in reversed(list(applied)):
        original, expected = applied[key]
        target, native = targets[key]
        try:
            if _same_setting(target.get_editor_property(native), expected):
                target.set_editor_property(native, original)
                if not _same_setting(target.get_editor_property(native), original):
                    raise RuntimeError("restore did not take effect")
            del applied[key]
        except Exception as exc:
            errors[key] = repr(exc)
    if errors:
        raise RuntimeError(f"Unconfirmed restoration: {errors}")


def settings(probe, changes=None, applied=None):
    """Unwrapped CDOs in UE 5.7.4 require the reflected C++ property names."""
    changes = changes or {}
    if set(changes) - {"auto_reimport_threshold", "throttle_cpu_when_not_foreground"}:
        raise ValueError("Startup detection requires an INI change and a fresh project launch")
    targets = _targets(probe)
    readback = {}
    for key, (target, native) in targets.items():
        try:
            readback[key] = target.get_editor_property(native)
        except Exception as exc:
            readback[key] = repr(exc)
    if applied is None:
        applied = {}
    for key, value in changes.items():
        if key == "throttle_cpu_when_not_foreground":
            if type(value) is not bool:
                raise ValueError("Expected a boolean throttle flag")
        elif type(value) not in (int, float) or not 0 <= value <= 60:
            raise ValueError("Expected a threshold in seconds, 0 to 60")
        if type(readback[key]) not in (bool, int, float):
            raise RuntimeError("Cannot read the original setting")
        if key in applied and not _same_setting(readback[key], applied[key][1]):
            raise RuntimeError(f"Setting changed outside this run: {key}")

    pending = {}
    try:
        for key, value in changes.items():
            target, native = targets[key]
            if target.get_editor_property(native) != readback[key]:
                raise RuntimeError(f"Setting changed during update: {key}")
            # A setter can raise after mutating the CDO. Register before writing.
            pending[key] = readback[key], value
            target.set_editor_property(native, value)
            readback[key] = target.get_editor_property(native)
            if not _same_setting(readback[key], value):
                raise RuntimeError(f"Unconfirmed {native}: {readback[key]}")
    except Exception:
        restore_settings(probe, pending)
        raise
    finally:
        # On failed rollback, keep only the entries still needing restoration.
        for key, (old, value) in pending.items():
            original = applied[key][0] if key in applied else old
            applied[key] = original, value
    return readback


def inside(root, path):
    path = Path(path).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError("Path outside the test run")
    return path


def check_run(root, project, opened, source, commands, log):
    root = Path(root).resolve()
    marker = root / ".stou-observer"
    if root == root.parent or not marker.is_file() or marker.is_symlink():
        raise ValueError("Missing disposable run marker")
    project, source, commands, log = [inside(root, p) for p in (project, source, commands, log)]
    if (project.name != "StoUProbe.uproject" or project != Path(opened).resolve()
            or not project.is_file() or log.suffix.lower() != ".jsonl"):
        raise ValueError("Not the designated StoUProbe project and JSONL log")
    if (source.is_relative_to(commands) or commands.is_relative_to(source)
            or project.is_relative_to(commands) or log.is_relative_to(commands)):
        raise ValueError("Use a dedicated command directory")
    settings = project.parent / "Config" / "DefaultEditorPerProjectUserSettings.ini"
    if f'SourceDirectory="{source.as_posix()}/",MountPoint="/Game/StoU/"'.casefold() not in (
            settings.read_text(encoding="utf-8").casefold()):
        raise ValueError("This is not the M0 monitored source directory")
    if not source.is_dir() or any(p.is_symlink() for p in source.iterdir()):
        raise ValueError("Use a local source directory without links")
    return project, source, commands


def add_revision(ue, texture, info, source):
    """Observe the in-memory AssetImportData independently of the on-disk source."""
    info["cached_registry_md5"] = info.pop("registry_md5", None)
    info["source_match"] = False
    try:
        data = texture.get_editor_property("asset_import_data")
        path = Path(data.get_first_filename()).resolve()
        info.update(source=path.name, source_path=str(path))
        if path.parent != source or path.suffix.lower() != ".png":
            raise ValueError("Texture refers outside the test sources")
        asset = ue.AssetRegistryHelpers.create_asset_data(texture)
        metadata = json.loads(asset.get_tag_value("AssetImportData"))
        digests = [entry.get("FileMD5", "").lower() for entry in metadata]
        info["registry_md5"] = digests
        digest = hashlib.md5(usedforsecurity=False)
        with path.open("rb") as stream:
            for part in iter(lambda: stream.read(1048576), b""):
                digest.update(part)
        info["source_md5"] = digest.hexdigest()
        info["source_match"] = digests == [info["source_md5"]]
    except Exception as exc:
        info["revision_error"] = repr(exc)
    return info


def board_material(ue, directory, name, texture=None, color=None):
    tools = ue.AssetToolsHelpers.get_asset_tools()
    material = tools.create_asset(name, directory, ue.Material, ue.MaterialFactoryNew())
    material.set_editor_property("shading_model", ue.MaterialShadingModel.MSM_UNLIT)
    mel = ue.MaterialEditingLibrary
    if texture is None:
        node = mel.create_material_expression(material, ue.MaterialExpressionConstant3Vector)
        node.set_editor_property("constant", ue.LinearColor(*color, 1.0))
        output = ""
    else:
        node = mel.create_material_expression(material, ue.MaterialExpressionTextureSample)
        node.set_editor_property("texture", texture)
        compression = texture.get_editor_property("compression_settings")
        sampler = ue.MaterialSamplerType
        if compression == ue.TextureCompressionSettings.TC_NORMALMAP:
            kind = sampler.SAMPLERTYPE_NORMAL
        elif compression == ue.TextureCompressionSettings.TC_MASKS:
            kind = sampler.SAMPLERTYPE_MASKS
        else:
            kind = sampler.SAMPLERTYPE_COLOR if texture.get_editor_property("srgb") else sampler.SAMPLERTYPE_LINEAR_COLOR
        node.set_editor_property("sampler_type", kind)
        output = "RGB"
        if kind == sampler.SAMPLERTYPE_NORMAL:
            # Display signed tangent-space values without clipping negative X/Y.
            for expression in (ue.MaterialExpressionMultiply, ue.MaterialExpressionAdd):
                op = mel.create_material_expression(material, expression)
                op.set_editor_property("const_b", 0.5)
                if not mel.connect_material_expressions(node, output, op, "A"):
                    raise RuntimeError("Cannot connect normal visualization")
                node, output = op, ""
    if not mel.connect_material_property(node, output, ue.MaterialProperty.MP_EMISSIVE_COLOR):
        raise RuntimeError("Cannot connect board material")
    mel.recompile_material(material)
    return material


def setup_boards(ue, probe):
    level = ue.get_editor_subsystem(ue.LevelEditorSubsystem)
    actors = ue.get_editor_subsystem(ue.EditorActorSubsystem)
    editor = ue.get_editor_subsystem(ue.UnrealEditorSubsystem)
    if ue.EditorLoadingAndSavingUtils.get_dirty_map_packages():
        raise RuntimeError("Will not close an unsaved map")
    pairs = []
    for path in ue.EditorAssetLibrary.list_assets(probe.DEST, recursive=True):
        obj = ue.load_asset(path)
        if isinstance(obj, ue.Texture2D):
            info = probe.texture_info(obj)
            if not info.get("source_match"):
                raise RuntimeError(f"Unconfirmed import revision for {path}")
            pairs.append((info["source"], obj))
    names = {name for name, _ in pairs}
    sources = {p.name for p in Path(probe.SOURCE).iterdir() if p.suffix.lower() == ".png"}
    if not pairs or names != sources or len(names) != len(pairs):
        raise RuntimeError("Each test source must have exactly one imported Texture2D")
    cols = math.ceil(math.sqrt(len(pairs) * 1.5))
    rows = math.ceil(len(pairs) / cols)
    directory = f"/Game/StoUObserver/Run_{time.time_ns()}"
    if not level.new_level(directory + "/Grid"):
        raise RuntimeError("Could not create a dedicated test level")
    cube = ue.load_asset("/Engine/BasicShapes/Cube")
    pitch = 110.0

    def board(row, col, material, size=1.0):
        location = ue.Vector(0, (col - (cols - 1) / 2) * pitch, ((rows - 1) / 2 - row) * pitch)
        actor = actors.spawn_actor_from_object(cube, location)
        actor.set_actor_scale3d(ue.Vector(0.01, size, size))
        actor.get_component_by_class(ue.StaticMeshComponent).set_material(0, material)

    cells = []
    for i, (name, texture) in enumerate(sorted(pairs)):
        row, col = divmod(i, cols)
        board(row, col, board_material(ue, directory, f"M_{i:02d}", texture))
        cells.append(dict(source=name, row=row, col=col, path=texture.get_path_name()))
    board(-MARKER_OFFSET, -MARKER_OFFSET, board_material(ue, directory, "M_TL", color=(1, 0, 1)), 0.22)
    board(rows - 1 + MARKER_OFFSET, cols - 1 + MARKER_OFFSET,
          board_material(ue, directory, "M_BR", color=(0, 1, 1)), 0.22)
    actors.select_nothing()
    if not ue.EditorAssetLibrary.save_directory(directory) or not level.save_current_level():
        raise RuntimeError("Could not save the observation grid")
    distance = pitch * max(cols * 0.8, rows * 1.35)
    editor.set_level_viewport_camera_info(ue.Vector(-distance, 0, 0), ue.Rotator())
    level.editor_invalidate_viewports()
    probe.log("boards", pid=os.getpid(), rows=rows, cols=cols, cells=cells,
              camera=editor.get_level_viewport_camera_info())


def manual_reimport(ue, probe, sources):
    if not isinstance(sources, list) or not sources or len(set(sources)) != len(sources):
        raise ValueError("Select distinct test sources")
    selected = {}
    for path in ue.EditorAssetLibrary.list_assets(probe.DEST, recursive=True):
        texture = ue.load_asset(path)
        if isinstance(texture, ue.Texture2D):
            info = probe.texture_info(texture)
            name = info.get("source")
            if name in sources and info.get("source_md5"):
                if name in selected or not texture.get_path_name().startswith(probe.DEST + "/"):
                    raise ValueError("Ambiguous test texture")
                selected[name] = texture
    if selected.keys() != set(sources):
        raise ValueError("Unknown or unavailable test source")
    manager = ue.InterchangeManager.get_interchange_manager_scripted()
    params = ue.ImportAssetParameters()
    params.set_editor_property("is_automated", True)
    for name, texture in selected.items():
        started = manager.scripted_reimport_asset_async(texture, params)
        probe.log("manual_reimport", source=name, started=started)


def run_editor(ue):
    env = os.environ
    project, source, commands = check_run(
        env["STOU_PROBE_ROOT"], env["STOU_PROBE_PROJECT"],
        ue.Paths.convert_relative_path_to_full(ue.Paths.get_project_file_path()),
        env["STOU_PROBE_SOURCE"], env["STOU_PROBE_COMMANDS"], env["STOU_PROBE_LOG"])
    # The M0 entry point installs its import listeners and performs setup on load.
    script = Path(__file__).resolve().parents[2] / "prototypes/m0/ue_probe.py"
    spec = importlib.util.spec_from_file_location("stou_probe", script)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    original_info = probe.texture_info

    def revision(texture):
        wall = time.time()
        return add_revision(ue, texture, dict(original_info(texture), wall=wall), source)

    probe.texture_info = revision
    # UE 5.7's Python GC visits the delegate wrappers to retain the transient
    # callable proxies. Keep the wrappers, not just the functions, across NewLevel.
    subsystem = ue.get_editor_subsystem(ue.ImportSubsystem)
    hooks = ((subsystem.on_asset_reimport, probe.on_reimport),
             (subsystem.on_asset_post_import, probe.on_post_import))

    def check_hooks(phase=None):
        repaired = []
        for delegate, callback in hooks:
            if not delegate.contains_callable(callback):
                delegate.add_callable_unique(callback)
                repaired.append(callback.__name__)
        if repaired or phase:
            bound = all(d.contains_callable(fn) for d, fn in hooks)
            probe.log("observer_hooks", phase=phase or "tick", bound=bound, repaired=repaired)
            if not bound:
                raise RuntimeError("Import callbacks unavailable")

    check_hooks("start")
    ue.unregister_slate_post_tick_callback(probe._handles.pop("tick"))
    last = 0.0
    has_boards = False
    initial = settings(probe)
    applied = {}

    def tick(_delta):
        nonlocal last, has_boards
        if time.monotonic() - last < 0.1:
            return
        last = time.monotonic()
        check_hooks()
        for path in sorted(commands.glob("*.json")):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            cmd = data.get("cmd") if isinstance(data, dict) else None
            if cmd not in ("boards", "set", "save", "report", "reimport", "quit"):
                continue
            try:
                path.unlink()
                probe.log("command", id=data.get("id"), cmd=cmd)
                if cmd == "boards" and not has_boards:
                    try:
                        setup_boards(ue, probe)
                    finally:
                        check_hooks("boards")
                    has_boards = True
                elif cmd == "set":
                    values = data.get("values", {})
                    current = settings(probe, values, applied)
                    probe.log("settings", applied=current)
                elif cmd == "save":
                    saved = ue.EditorAssetLibrary.save_directory(probe.DEST, only_if_is_dirty=True, recursive=True)
                    probe.log("saved", success=saved, dirty=probe.dirty_packages())
                elif cmd == "report":
                    probe.log("settings", applied=settings(probe))
                    probe.report()
                elif cmd == "reimport":
                    manual_reimport(ue, probe, data.get("sources"))
                elif cmd == "quit":
                    if applied:
                        restore_settings(probe, applied)
                        probe.log("restored", settings=settings(probe))
                    probe.log("quitting")
                    probe.shutdown()
                    probe.log("observer_hooks", phase="shutdown",
                              bound=any(d.contains_callable(fn) for d, fn in hooks))
                    ue.SystemLibrary.quit_editor()
                    return
            except Exception as exc:
                probe.log("observer_error", id=data.get("id"), cmd=cmd, error=repr(exc))

    probe._handles["tick"] = ue.register_slate_post_tick_callback(tick)
    probe.report()
    probe.log("observer_ready", pid=os.getpid(), project=str(project), settings=initial)


def capture_window(pid):
    """Print only this test editor's client area. Never fall back to a screen grab."""
    import ctypes as ct
    import struct
    from ctypes import wintypes as win
    from PIL import Image

    user = ct.windll.user32
    gdi = ct.windll.gdi32
    matches = []
    callback = ct.WINFUNCTYPE(win.BOOL, win.HWND, win.LPARAM)

    @callback
    def select(hwnd, _):
        owner = win.DWORD()
        user.GetWindowThreadProcessId(win.HWND(hwnd), ct.byref(owner))
        if owner.value == pid and user.IsWindowVisible(win.HWND(hwnd)) and not user.IsIconic(win.HWND(hwnd)):
            title = ct.create_unicode_buffer(512)
            user.GetWindowTextW(win.HWND(hwnd), title, len(title))
            if "StoUProbe" in title.value:
                matches.append(win.HWND(hwnd))
        return True

    user.EnumWindows(select, 0)
    if len(matches) != 1:
        raise RuntimeError("Expected one visible StoUProbe editor window for the selected PID")
    hwnd = matches[0]
    rect = win.RECT()
    user.GetClientRect(hwnd, ct.byref(rect))
    w, h = rect.right, rect.bottom
    if not (100 <= w <= 8192 and 100 <= h <= 8192):
        raise RuntimeError("Invalid editor dimensions")
    bitmap_header = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ct.c_void_p()
    gdi.CreateCompatibleDC.restype = gdi.CreateDIBSection.restype = gdi.SelectObject.restype = win.HANDLE
    dc = win.HDC(gdi.CreateCompatibleDC(None))
    bitmap = win.HBITMAP(gdi.CreateDIBSection(dc, bitmap_header, 0, ct.byref(bits), None, 0))
    previous = win.HANDLE(gdi.SelectObject(dc, bitmap))
    try:
        if not (bits and previous and user.PrintWindow(hwnd, dc, 3)):  # client only + full content
            raise RuntimeError("Could not read the test editor client")
        gdi.GdiFlush()
        return Image.frombytes("RGB", (w, h), ct.string_at(bits, w * h * 4), "raw", "BGRX")
    finally:
        gdi.SelectObject(dc, previous)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def marker_centers(rgb, opposite):
    """Find compact magenta or cyan squares, excluding long strips and texture regions."""
    import re
    from PIL import ImageChops

    hot, cold, blue = rgb[opposite], rgb[1 - opposite], rgb[2]
    contrast = ImageChops.subtract(ImageChops.darker(hot, blue), cold)
    pixels = contrast.point(lambda v: 255 if v > 48 else 0).tobytes()
    groups = {}
    for span in re.finditer(b"\xff{3,}", pixels):
        y, x = divmod(span.start(), contrast.width)
        width = span.end() - span.start()
        if width > 140:
            continue
        key = round((x + width / 2) / 2)
        groups.setdefault(key, []).append((x + width / 2, y, width))
    for spans in groups.values():
        start = 0
        for i in range(1, len(spans) + 1):
            if i < len(spans) and spans[i][1] == spans[i - 1][1] + 1:
                continue
            x, y, width = spans[(start + i) // 2]
            if width * 0.72 <= i - start <= width * 1.3:
                yield x, y, width
            start = i


def find_grid(image, rows, cols):
    rgb = image.split()
    options = []
    right = list(marker_centers(rgb, 1))
    for x, y, w in marker_centers(rgb, 0):
        for x2, y2, w2 in right:
            dx = (x2 - x) / (cols - 1 + 2 * MARKER_OFFSET)
            dy = (y2 - y) / (rows - 1 + 2 * MARKER_OFFSET)
            if dx >= 24 and abs(dx - dy) < dx * 0.05 and all(0.13 * dx <= v <= 0.25 * dx + 2 for v in (w, w2)):
                options.append((x, y, dx, dy))
    if len(options) != 1:
        raise ValueError(f"Expected one visible grid, found {len(options)}")
    return options[0]


def sample_grid(image, grid, layout):
    from PIL import Image

    x, y, dx, dy = grid
    rows, cols = layout["rows"], layout["cols"]
    for col, row, hot in ((0, 0, 0), (cols - 1 + 2 * MARKER_OFFSET, rows - 1 + 2 * MARKER_OFFSET, 1)):
        pixel = image.getpixel((round(x + col * dx), round(y + row * dy)))
        if min(pixel[hot], pixel[2]) - pixel[1 - hot] <= 48:
            raise ValueError("Viewport grid moved or was hidden")
    result = Image.new("RGB", (cols * PATCH, rows * PATCH))
    for cell in layout["cells"]:
        row, col = cell["row"], cell["col"]
        cx, cy = x + (col + MARKER_OFFSET) * dx, y + (row + MARKER_OFFSET) * dy
        half = 0.42 * min(dx, dy)
        tile = image.crop((cx - half, cy - half, cx + half, cy + half))
        result.paste(tile.resize((PATCH, PATCH), Image.Resampling.BOX), (col * PATCH, row * PATCH))
    return result


def records(path):
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def capture(args, on_baseline=None):
    root = args.root.resolve()
    marker = root / ".stou-observer"
    if not marker.is_file() or marker.is_symlink() or args.pid <= 0:
        raise ValueError("Expected a marked observation run")
    log = inside(root, args.log)
    layout = None
    ready = None
    for row in records(log):
        if row["kind"] == "observer_ready":
            ready, layout = row, None
        elif row["kind"] == "boards":
            layout = row
        elif row["kind"] == "quitting":
            ready = layout = None
    if not ready or not layout or ready["pid"] != args.pid or layout["pid"] != args.pid:
        raise ValueError("Wait for observer_ready and boards for this editor process")
    if inside(root, ready["project"]).name != "StoUProbe.uproject":
        raise ValueError("Unrecognized project")
    if not (0 < args.seconds <= 120 and 0.05 <= args.interval <= 5):
        raise ValueError("Invalid duration or sample interval")
    out = inside(root, args.out)
    out.mkdir(exist_ok=False)
    layout["project"] = ready["project"]
    grid = None
    count = 0
    first_wall = time.time()
    start = time.monotonic()
    with (out / "frames.jsonl").open("x", encoding="utf-8") as stream:
        print(json.dumps(layout), file=stream)
        while time.monotonic() - start < args.seconds:
            tick, before = time.monotonic(), time.time()
            image = capture_window(args.pid)
            wall = time.time()
            try:
                if grid is None:
                    grid = find_grid(image, layout["rows"], layout["cols"])
                sample = sample_grid(image, grid, layout)
                name = f"{count:05d}.png"
                sample.save(out / name)
                row = dict(kind="frame", wall=wall, started_wall=before, name=name)
                count += 1
            except ValueError as exc:
                row = dict(kind="unobserved", wall=wall, reason=str(exc))
            print(json.dumps(row), file=stream, flush=True)
            if on_baseline is not None and count == 6:
                on_baseline()
                on_baseline = None
            time.sleep(max(0, tick + args.interval - time.monotonic()))
    # A fresh report must precede the entire reference clip, with no intervening
    # asset changes. Never use a report from a previous editor session.
    report = None
    for row in records(log):
        if row["wall"] < layout["wall"]:
            continue
        if row["kind"] in ("reimport", "post_import", "manual_reimport", "quitting", "observer_ready"):
            report = None
        elif row["kind"] == "report" and row["wall"] < first_wall:
            report = row
    if report is not None:
        (out / "report.json").write_text(json.dumps(report), encoding="utf-8")
    return {"captured": count, "frames": str(out), "report": report is not None}


def _clip(directory):
    rows = list(records(directory / "frames.jsonl"))
    if len(rows) < 4:
        raise ValueError("Need a board layout and at least three observations")
    layout, frames = rows[0], rows[1:]
    cells = layout["cells"]
    if (len({cell["source"] for cell in cells}) != len(cells)
            or len({cell["path"] for cell in cells}) != len(cells)
            or len({(cell["row"], cell["col"]) for cell in cells}) != len(cells)
            or any(not (0 <= c["row"] < layout["rows"] and 0 <= c["col"] < layout["cols"])
                   for c in cells)):
        raise ValueError("Board locations, textures and sources must correspond one to one")
    if (any(entry["kind"] != "frame" or not math.isfinite(entry["started_wall"])
            or not math.isfinite(entry["wall"]) or entry["started_wall"] > entry["wall"]
            for entry in frames)
            or len({entry["name"] for entry in frames}) != len(frames)
            or any(a["wall"] >= b["started_wall"] for a, b in zip(frames, frames[1:]))):
        raise ValueError("Need uninterrupted observations")
    return layout, frames


def _reference(reference, layout, log, targets):
    other, clip = _clip(reference)
    if (not layout.get("project") or any(other.get(k) != layout[k] for k in ("project", "rows", "cols", "cells"))
            or not (clip[-1]["wall"] < log[0]["started_wall"] or log[-1]["wall"] < clip[0]["started_wall"])):
        raise ValueError("Reference must be a separate capture of the same project and board layout")
    report = json.loads((reference / "report.json").read_text(encoding="utf-8"))
    if report["kind"] != "report" or not other["wall"] <= report["wall"] < clip[0]["started_wall"]:
        raise ValueError("A fresh UE report must precede the reference capture")
    versions, paths = {}, {}
    for texture in report["textures"]:
        name = texture.get("source")
        if name not in targets:
            continue
        digest = texture.get("source_md5")
        path = Path(texture.get("source_path", ""))
        if (name in versions or texture.get("source_match") is not True or texture.get("revision_error")
                or not path.is_absolute() or path.name != name or not targets[name].get("path")
                or texture.get("path") != targets[name]["path"] or not isinstance(digest, str)
                or len(digest) != 32 or any(c not in "0123456789abcdef" for c in digest)
                or texture.get("registry_md5") != [digest]):
            raise ValueError("Missing or inconsistent reference revision")
        versions[name], paths[name] = digest, str(path)
    if versions.keys() != targets.keys():
        raise ValueError("Reference did not confirm every requested board")
    return clip, versions, paths


def compare(frames, sources, after, reference=None):
    """Visual evidence only. The caller must first match import revisions to the batch."""
    from PIL import Image, ImageChops, ImageStat

    layout, log = _clip(frames)
    targets = {cell["source"]: cell for cell in layout["cells"] if cell["source"] in sources}
    if (not isinstance(sources, list) or not sources or len(targets) != len(sources)
            or set(sources) != targets.keys() or not math.isfinite(after)):
        raise ValueError("Select distinct monitored sources and a verified import cutoff")
    if len(log) < 6 or log[2]["wall"] >= after or log[-3]["started_wall"] < after:
        raise ValueError("Need continuous observations and at least three frames before and after import")

    def patches(path):
        with Image.open(path) as image:
            if image.size != (layout["cols"] * PATCH, layout["rows"] * PATCH):
                raise ValueError("Wrong grid dimensions")
            for cell in targets.values():
                x, y = cell["col"] * PATCH, cell["row"] * PATCH
                yield image.crop((x, y, x + PATCH, y + PATCH))

    def delta(a, b):
        return max(ImageStat.Stat(ImageChops.difference(a, b)).rms)

    def samples(directory, entries):
        return [list(patches(inside(directory.resolve(), directory / entry["name"]))) for entry in entries]

    images = samples(frames, log)
    versions, paths = {}, {}
    if reference is not None:
        clip, versions, paths = _reference(reference, layout, log, targets)
        references = samples(reference, clip)
    else:
        references = images[-3:]
    expected = references[-1]
    first_match = 0
    for i, name in enumerate(targets):
        change = delta(images[0][i], expected[i])
        limit = max(1.5, 0.18 * change)
        if change < 5 or any(delta(images[0][i], image[i]) > limit for image in images[:3]):
            raise ValueError(f"Indistinguishable change or unstable baseline on {name}")
        if any(delta(image[i], expected[i]) > limit for image in references):
            raise ValueError(f"Unstable reference on {name}")
        last_bad = max((j for j, image in enumerate(images)
                        if log[j]["started_wall"] < after or delta(image[i], expected[i]) > limit),
                       default=-1)
        first_match = max(first_match, last_bad + 1)
    if first_match > len(log) - 3:
        raise ValueError("Changed boards did not remain stable")
    settled = log[first_match]["wall"]
    if reference is None:
        return dict(verified=False, visible_wall=None, settled_wall=settled,
                    reason="No independent reference capture")
    return dict(verified=True, visible_wall=settled, boards=len(targets),
                first_wall=log[0]["started_wall"], baseline_wall=log[2]["wall"],
                after=after, last_wall=log[-1]["wall"], sources=list(sources),
                paths={name: cell["path"] for name, cell in targets.items() if "path" in cell},
                max_gap_s=max(b["wall"] - a["wall"] for a, b in zip(log, log[1:])),
                reference="provided", reference_md5=versions, source_paths=paths)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    watch = commands.add_parser("capture")
    for key in ("root", "out", "log"):
        watch.add_argument("--" + key, type=Path, required=True)
    watch.add_argument("--pid", type=int, required=True)
    watch.add_argument("--seconds", type=float, default=12)
    watch.add_argument("--interval", type=float, default=0.2)
    check = commands.add_parser("compare")
    check.add_argument("--frames", type=Path, required=True)
    check.add_argument("--sources", type=Path, required=True)
    check.add_argument("--reference", type=Path)
    check.add_argument("--after", type=float, required=True)
    args = parser.parse_args()
    if args.cmd == "capture":
        result = capture(args)
    else:
        sources = json.loads(args.sources.read_text(encoding="utf-8-sig"))
        try:
            result = compare(args.frames, sources, args.after, args.reference)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result = dict(verified=False, visible_wall=None, reason=str(exc))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    if "unreal" in sys.modules:
        run_editor(sys.modules["unreal"])
    else:
        main()
