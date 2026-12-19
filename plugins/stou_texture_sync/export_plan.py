"""Resolve Painter's full file list once, then select the current batch from it."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .naming import NamingError, plan_outputs, udim_to_uv, uv_to_udim, validate_binding_uniqueness
from .publish import STAGE_MARKER


@dataclass(frozen=True)
class Output:
    texture_set: str
    udim: int | None
    final_name: str
    size: tuple[int, int]
    optional: bool


def _stage_files(stage_dir, textures, *, written=False) -> dict[Path, object]:
    """Keep the stack key, not just a basename, when comparing two Painter results."""
    stage = Path(stage_dir).resolve()
    files, seen = {}, set()
    for key, paths in textures.items():
        for path in paths:
            candidate = stage / path
            resolved = candidate.resolve()
            if (resolved.parent != stage or resolved.name == STAGE_MARKER
                    or candidate.is_symlink() or resolved.suffix.lower() != ".png"):
                raise ValueError(f"预期暂存目录下的 PNG 文件：{candidate.name}")
            folded = resolved.name.casefold()
            if folded in seen:
                raise ValueError(f"预设重复输出：{candidate.name}")
            if written and not resolved.is_file():
                raise ValueError(f"暂存文件不存在：{candidate.name}")
            seen.add(folded)
            files[resolved] = key
    return files


def output_size(config, binding, udim, dimensions):
    exponent = binding.tile_size_log2.get(udim, binding.size_log2 or config.size_log2)
    width, height = dimensions
    if any(not isinstance(side, int) or side <= 0 for side in (width, height)):
        raise ValueError("无法确定贴图长宽比")
    return tuple(max(1, round((1 << exponent) * side / max(width, height)))
                 for side in (width, height))


def build_plan(config, templates, stage_dir, planned, available_tiles, *,
               resolutions, optional_outputs=None):
    """Build a complete preview across enabled bindings, before invoking export."""
    bindings = {name: b for name, b in config.texture_sets.items() if b.enabled}
    required = {}
    for name, binding in bindings.items():
        if name not in available_tiles:
            raise ValueError(f"工程中找不到 Texture Set：{name}")
        udims = {uv_to_udim(*tile) for tile in available_tiles[name]}
        if (binding.mode == "body_part" and binding.tile_parts.keys() != udims
                or not binding.tile_size_log2.keys() <= udims):
            raise NamingError(f"{name}：Tile 绑定与当前工程不一致")
        for udim in udims or {None}:
            if (name, udim) not in resolutions:
                raise ValueError(f"无法确定 {name} {udim or ''} 的贴图尺寸")
            size = output_size(config, binding, udim, resolutions[name, udim])
            for index in range(len(templates)):
                required[name, udim, index] = size

    validate_binding_uniqueness(config, templates, available_tiles)
    files = _stage_files(stage_dir, planned)
    grouped = {}
    for path, key in files.items():
        name = key[0] if isinstance(key, tuple) else key
        grouped.setdefault(name, []).append(str(path))
    names = plan_outputs(grouped, templates, {k: b.to_naming() for k, b in bindings.items()})
    if not names:
        raise ValueError("没有可导出的图片，请检查启用的绑定")
    outputs = {}
    for source, match in names.items():
        name, udim, index = match.texture_set, match.udim, match.template_index
        tiles = available_tiles[name]
        if udim is None and len(tiles) == 1 and "$udim" not in templates[index]:
            udim = uv_to_udim(*tiles[0])
        size = required.pop((name, udim, index), None)
        if size is None:
            raise ValueError(f"{name}：无效或重复的 Tile 输出 {udim}")
        optional = index in (optional_outputs or {}).get(name, ())
        path = Path(source)
        outputs[path, files[path]] = Output(name, udim, match.final_name, size, optional)
    if required:
        name, udim, index = sorted(required)[0]
        raise ValueError(f"预计清单缺少 {name} {udim or ''} 的 {templates[index]}")
    return outputs


def select_batch(plan, batch):
    if batch.full:
        return plan
    selected = {}
    remaining = {(name, tile) for name, tiles in batch.scope.items() for tile in tiles or {None}}
    for key, output in plan.items():
        if output.texture_set not in batch.scope:
            continue
        tiles = batch.scope[output.texture_set]
        tile = udim_to_uv(output.udim) if output.udim is not None else None
        if tiles is None or tile in tiles:
            selected[key] = output
            remaining.discard((output.texture_set, tile if tiles is not None else None))
    if remaining or not selected:
        raise ValueError("本批变化不在已核对的 Texture Set 或 Tile 清单中")
    return selected


def check_listing(stage_dir, textures, plan):
    if _stage_files(stage_dir, textures).items() != plan.keys():
        raise ValueError("Painter 预列结果与本批输出清单不一致")


@dataclass
class ValidationOutcome:
    outcome: str
    staged: dict[str, str] = field(default_factory=dict)
    not_written: list[str] = field(default_factory=list)
    error: str = ""


def validate_export(plan, stage_dir, export_status, export_message, actual_textures):
    """Only a successful Painter result matching the selected preview may proceed."""
    if export_status != "Success":
        code = "naming_error" if export_status == "NamingError" else "export_not_success"
        return ValidationOutcome(code, error=export_message or str(export_status))
    try:
        actual = _stage_files(stage_dir, actual_textures, written=True).items()
        if actual - plan.keys():
            raise ValueError("实际输出包含未预列的文件或材质组")
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as exc:
        return ValidationOutcome("unexpected_outputs", error=str(exc))
    missing = [plan[key] for key in plan.keys() - actual]
    required = sorted(output.final_name for output in missing if not output.optional)
    omitted = sorted(output.final_name for output in missing)
    if required or not actual:
        description = "缺少必需图：" + "、".join(required) if required else "没有实际导出任何贴图"
        return ValidationOutcome("missing_outputs", not_written=omitted, error=description)
    staged = {plan[key].final_name: str(key[0]) for key in actual}
    return ValidationOutcome("ready", staged, omitted)
