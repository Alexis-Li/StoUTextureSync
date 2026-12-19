"""Map Painter output file names to final source-image names.

Templates come from the export preset (for example
``T_$textureSet_Albedo(_$colorSpace)(_$udim)``). The Texture Set name is taken
from the binding, never guessed from underscores in the file name.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache


class NamingError(ValueError):
    """A configuration or output that cannot be mapped to one unique final name."""


_TOKENS = {
    "textureSet": None,  # replaced by the escaped bound Texture Set name
    # A colour-space name contains a letter, so a bare Tile number is never taken for one.
    "colorSpace": r"(?P<colorSpace>[A-Za-z0-9\-]*[A-Za-z][A-Za-z0-9\-]*)",
    "udim": r"(?P<udim>1[0-9]{3})",
}


@lru_cache(maxsize=256)
def template_regex(template: str, texture_set: str) -> re.Pattern:
    """Compile a preset file-name template for one bound Texture Set."""
    def expression(nodes):
        for node in nodes:
            if isinstance(node, str):
                yield re.escape(node)
            elif node[0] == "group":
                yield "(?:" + "".join(expression(node[1])) + ")?"
            elif node[1] == "textureSet":
                yield f"(?P<textureSet>{re.escape(texture_set)})"
            else:
                yield _TOKENS[node[1]]

    return re.compile("^" + "".join(expression(_template(template))) + r"\.(?P<ext>[A-Za-z0-9]+)$")


def map_type(template: str) -> str:
    """The literal map-type part of a template: T_$textureSet_Albedo(...) -> Albedo."""
    nodes = _template(template)
    if ("tok", "textureSet") in nodes:
        nodes = nodes[nodes.index(("tok", "textureSet")) + 1:]
    tail = "".join(node for node in nodes if isinstance(node, str)).strip("_")
    if not tail or any(isinstance(node, tuple) and node[0] == "tok" for node in nodes):
        raise NamingError(f"template has no literal map type: {template!r}")
    return tail


def udim_to_uv(udim: int) -> tuple[int, int]:
    if type(udim) is not int or not 1001 <= udim <= 1999:
        raise NamingError(f"invalid UDIM {udim!r}")
    index = udim - 1001
    return index % 10, index // 10


def uv_to_udim(u: int, v: int) -> int:
    if type(u) is not int or type(v) is not int or not 0 <= u <= 9 or v < 0 or u + 10 * v > 998:
        raise NamingError(f"invalid Tile coordinates {(u, v)!r}")
    return 1001 + u + 10 * v


@dataclass
class TextureSetNaming:
    """Naming configuration of one bound Texture Set."""

    texture_set: str
    mode: str = "keep"                     # "keep" or "body_part"
    strip_tile_suffix: bool = True
    character_prefix: str = ""
    tile_parts: dict[int, str] = field(default_factory=dict)  # UDIM -> body part

    def validate(self) -> None:
        if self.mode not in ("keep", "body_part"):
            raise NamingError(f"unknown naming mode {self.mode!r}")
        validate_basename(self.texture_set)
        for udim, part in self.tile_parts.items():
            if type(udim) is not int or not 1001 <= udim <= 1999:
                raise NamingError(f"{self.texture_set}: invalid UDIM {udim!r}")
            if not _valid_part(part):
                raise NamingError(f"{self.texture_set}: invalid name part {part!r}")
        if self.character_prefix and not _valid_part(self.character_prefix):
            raise NamingError(f"{self.texture_set}: invalid name part {self.character_prefix!r}")
        if self.mode == "body_part":
            if not self.tile_parts:
                raise NamingError(f"{self.texture_set}: body-part mode needs a Tile mapping")
            parts = list(self.tile_parts.values())
            if len({part.casefold() for part in parts}) != len(parts):
                raise NamingError(f"{self.texture_set}: two Tiles map to the same body part")


def _valid_part(part: str) -> bool:
    return isinstance(part, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-]*", part))


def validate_basename(name: str) -> None:
    if (not isinstance(name, str) or not name or name.endswith((" ", "."))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3]",
                            name.split(".", 1)[0], re.IGNORECASE)):
        raise NamingError(f"unsafe file name {name!r}")


@dataclass(frozen=True)
class NamedOutput:
    texture_set: str
    final_name: str
    udim: int | None
    template_index: int


def _target_stem(template, naming, stem, udim, color, tile_suffix):
    """Apply the same rule to literal outputs and potential colour-space variants."""
    if naming.mode == "keep":
        if not (tile_suffix and naming.strip_tile_suffix):
            return stem
        # The separator belongs to the template, never to the Texture Set name.
        before = template.partition("$udim")[0]
        result = stem[:-5] if before.endswith(("_", ".", "-")) else stem[:-4]
        if not result:
            raise NamingError(f"{template!r}: removing the Tile would leave an empty name")
        return result
    if udim is None:
        raise NamingError(f"{naming.texture_set}: body-part mode needs a Tile suffix")
    part = naming.tile_parts.get(udim)
    if part is None:
        raise NamingError(f"{naming.texture_set}: Tile {udim} has no body-part mapping")
    prefix = f"{naming.character_prefix}_" if naming.character_prefix else ""
    suffix = f"_{color}" if color else ""
    return f"T_{prefix}{part}_{map_type(template)}{suffix}"


def _match_output(file_name: str, templates: list[str], naming: TextureSetNaming) -> NamedOutput:
    validate_basename(file_name)
    matches = []
    for index, template in enumerate(templates):
        match = template_regex(template, naming.texture_set).fullmatch(file_name)
        if match:
            matches.append((index, match))
    if not matches:
        raise NamingError(f"{file_name}: does not match any preset template")
    if len(matches) > 1:
        raise NamingError(f"{file_name}: matches several preset templates")
    index, match = matches[0]
    fields = match.groupdict()
    udim = int(fields["udim"]) if fields.get("udim") else None
    if udim is not None and not 1001 <= udim <= 1999:
        raise NamingError(f"{file_name}: invalid UDIM {udim}")
    stem, ext = os.path.splitext(file_name)
    tile_suffix = udim is not None and match.end("udim") == len(stem)
    name = _target_stem(templates[index], naming, stem, udim, fields.get("colorSpace"), tile_suffix) + ext
    validate_basename(name)
    return NamedOutput(naming.texture_set, name, udim, index)


def final_name(file_name: str, templates: list[str], naming: TextureSetNaming) -> str:
    """Return the final source-image name for one exported file."""
    naming.validate()
    return _match_output(file_name, templates, naming).final_name


_COLOR_SPACE_RE = re.compile(r"[a-z0-9\-]*[a-z][a-z0-9\-]*")
_COLOR_CHARS_RE = re.compile(r"[a-z0-9\-]*")


@dataclass(frozen=True)
class FinalNamePattern:
    """The set of final file stems (no extension, case-folded) one template can produce.

    ``suffix is None`` is the exact stem ``prefix``. Otherwise the stem is
    ``prefix + C + suffix`` where ``C`` is any legal ``$colorSpace`` value.
    """

    prefix: str
    suffix: str | None = None
    label: str = field(default="", compare=False)

    def describe(self) -> str:
        return self.label or (self.prefix if self.suffix is None
                              else f"{self.prefix}<colorSpace>{self.suffix}")


def _parse_template(template: str) -> tuple:
    """Nested tuples of literal characters, ('tok', name) and ('group', children)."""
    if not template or "\0" in template:
        raise NamingError(f"invalid preset template {template!r}")
    stack: list[list] = [[]]
    tokens = set()
    i = 0
    while i < len(template):
        char = template[i]
        if char == "(":
            stack.append([])
        elif char == ")":
            if len(stack) == 1:
                raise NamingError(f"unbalanced ')' in template {template!r}")
            children = tuple(stack.pop())
            stack[-1].append(("group", children))
        elif char == "$":
            match = re.match(r"\$([A-Za-z]+)", template[i:])
            if not match or match.group(1) not in _TOKENS:
                raise NamingError(f"unsupported token in template {template!r} at {i}")
            name = match.group(1)
            if name in tokens:
                raise NamingError(f"repeated token in template {template!r} at {i}")
            tokens.add(name)
            stack[-1].append(("tok", name))
            i += len(name) + 1
            continue
        else:
            stack[-1].append(char)
        i += 1
    if len(stack) > 1:
        raise NamingError(f"unbalanced '(' in template {template!r}")
    return tuple(stack[0])


@lru_cache(maxsize=128)
def _template(template: str) -> tuple:
    nodes = _parse_template(template)
    _validate_token_boundaries(template, nodes)
    return nodes


def _has_token(nodes: tuple, name: str) -> bool:
    return any(node == ("tok", name) or (isinstance(node, tuple) and node[0] == "group"
                                         and _has_token(node[1], name)) for node in nodes)


def _variants(nodes: tuple, with_udim: bool, omit_udim_groups: bool = False) -> list[list]:
    """Every flat token sequence an optional-group choice can produce."""
    variants: list[list] = [[]]
    for node in nodes:
        if isinstance(node, tuple) and node[0] == "group":
            included = _variants(node[1], with_udim, omit_udim_groups)
            if _has_token(node[1], "udim"):
                # ``omit_udim_groups``: template_regex also accepts the group left out.
                choices = (included + [[]] if omit_udim_groups else included) if with_udim else [[]]
            else:
                choices = included + [[]]
        else:
            choices = [[node]]
        variants = [variant + choice for variant in variants for choice in choices]
    return variants


_BOUNDARY_FILLER_RE = re.compile(r"[A-Za-z0-9\-]*")


def _validate_token_boundaries(template: str, nodes: tuple) -> None:
    """Reject ``$colorSpace`` and ``$udim`` with no separator that a colour space cannot contain."""
    wanted = {("tok", "colorSpace"), ("tok", "udim")}
    for variant in _variants(nodes, with_udim=True):
        last_index, last_token = None, None
        for index, node in enumerate(variant):
            if node not in wanted:
                continue
            if last_token is not None and node != last_token:
                between = variant[last_index + 1:index]
                if (all(isinstance(item, str) for item in between)
                        and _BOUNDARY_FILLER_RE.fullmatch("".join(between))):
                    raise NamingError(
                        f"template {template!r}: $colorSpace and $udim need a separator other "
                        f"than letters, digits or '-' between them")
            last_index, last_token = index, node


def _patterns(template: str, texture_set: str, udim: int | None, *,
              naming: TextureSetNaming | None = None, omit_udim=False) -> tuple[FinalNamePattern, ...]:
    nodes = _template(template)
    if udim is None and ("tok", "udim") in nodes:
        raise NamingError(f"{texture_set}: the preset requires a Tile suffix")
    # NUL cannot appear in any valid basename. It represents an arbitrary colour space.
    values = {("tok", "textureSet"): texture_set, ("tok", "udim"): str(udim), ("tok", "colorSpace"): "\0"}
    patterns = []
    for variant in _variants(nodes, udim is not None, omit_udim):
        stem = "".join(values.get(node, node) for node in variant)
        if naming is not None:
            tile = udim if ("tok", "udim") in variant else None
            stem = _target_stem(template, naming, stem, tile, "\0" if "\0" in stem else None,
                                tile is not None and variant[-1] == ("tok", "udim"))
        validate_basename(stem.replace("\0", "c") + ".png")
        prefix, hole, suffix = stem.casefold().partition("\0")
        pattern = FinalNamePattern(prefix, suffix if hole else None, stem.replace("\0", "<colorSpace>") + ".png")
        if pattern not in patterns:
            patterns.append(pattern)
    return tuple(patterns)


@lru_cache(maxsize=512)
def source_name_patterns(template: str, texture_set: str, udim: int | None, *,
                         include_optional_udim_omit: bool = False) -> tuple[FinalNamePattern, ...]:
    """Possible export stems, optionally including omitted Tile groups accepted by the matcher."""
    return _patterns(template, texture_set, udim, omit_udim=include_optional_udim_omit)


def pattern_matches_template(emitted: FinalNamePattern, template: str, texture_set: str,
                             current_udim: int | None) -> bool:
    """Whether ``template`` would also accept a file stem ``emitted`` describes at run time.

    A literal stem is checked with the very regex ``final_name`` applies, so every Tile number
    the template accepts counts. A stem with a ``$colorSpace`` hole is compared with the
    patterns of each Tile number it can contain.
    """
    if emitted.suffix is None:
        raw_rx = template_regex(template, texture_set)
        if emitted.label and raw_rx.fullmatch(emitted.label):
            return True
        rx = re.compile(raw_rx.pattern, re.IGNORECASE)
        return rx.fullmatch(f"{emitted.prefix}.png") is not None
    text = f"{emitted.prefix} {emitted.suffix}"
    candidates: set[int | None] = {None, 1001, *(int(found) for found in re.findall(r"(?=(1\d{3}))", text))}
    if current_udim is not None:
        candidates.add(current_udim)
    for udim in candidates:
        try:
            accepted = source_name_patterns(template, texture_set, udim,
                                            include_optional_udim_omit=True)
        except NamingError:
            continue
        if any(patterns_overlap(emitted, pattern) for pattern in accepted):
            return True
    return False


def final_name_patterns(template: str, naming: TextureSetNaming,
                        udim: int | None) -> tuple[FinalNamePattern, ...]:
    """All final-stem patterns one binding can produce, including optional colour spaces."""
    naming.validate()
    return _patterns(template, naming.texture_set, udim, naming=naming)


def _legal_chars(text: str) -> bool:
    return _COLOR_CHARS_RE.fullmatch(text) is not None


def _legal_color(text: str) -> bool:
    return _COLOR_SPACE_RE.fullmatch(text) is not None


def _holes_overlap(p1: str, s1: str, p2: str, s2: str) -> bool:
    """Whether p1+C1+s1 == p2+C2+s2 for some legal colour spaces C1 and C2."""
    if len(p1) > len(p2):
        p1, s1, p2, s2 = p2, s2, p1, s1
    if not p2.startswith(p1):
        return False
    dp = p2[len(p1):]                      # C1 + s1 == dp + C2 + s2
    if len(s2) > len(s1):
        if not s2.endswith(s1):
            return False
        return _legal_chars(dp) and _legal_chars(s2[:len(s2) - len(s1)])  # C1 == dp+C2+ds
    if not s1.endswith(s2):
        return False
    ds = s1[:len(s1) - len(s2)]            # C1 + ds == dp + C2
    if _legal_chars(dp) and _legal_chars(ds):
        return True
    for k in range(1, len(dp)):            # dp == C1 + t and ds == t + C2
        if (ds.startswith(dp[len(dp) - k:]) and _legal_color(dp[:len(dp) - k])
                and _legal_color(ds[k:])):
            return True
    return False


def patterns_overlap(a: FinalNamePattern, b: FinalNamePattern) -> bool:
    """Whether two patterns can produce the same final stem."""
    if a.suffix is None and b.suffix is None:
        return a.prefix == b.prefix
    if a.suffix is None or b.suffix is None:
        literal, hole = (a, b) if a.suffix is None else (b, a)
        text = literal.prefix
        if (len(text) < len(hole.prefix) + len(hole.suffix) or not text.startswith(hole.prefix)
                or not text.endswith(hole.suffix)):
            return False
        return _legal_color(text[len(hole.prefix):len(text) - len(hole.suffix)])
    return _holes_overlap(a.prefix, a.suffix, b.prefix, b.suffix)


def find_pattern_overlaps(items) -> list[tuple]:
    """Return ``(owner_a, pattern_a, owner_b, pattern_b)`` for every colliding pair.

    ``items`` is an iterable of ``(owner, pattern)``; pairs of one owner never collide.
    """
    literals: dict[str, list] = {}
    holes: dict[str, list] = {}
    for owner, pattern in items:
        bucket = literals if pattern.suffix is None else holes
        bucket.setdefault(pattern.prefix, []).append((owner, pattern))
    found = []

    def add(first, second):
        if first[0] != second[0] and patterns_overlap(first[1], second[1]):
            found.append((*first, *second))

    for prefix, group in literals.items():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                add(first, second)
        for end in range(len(prefix) + 1):
            for hole in holes.get(prefix[:end], ()):
                for literal in group:
                    add(literal, hole)
    for prefix, group in holes.items():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                add(first, second)
        for end in range(len(prefix)):
            for shorter in holes.get(prefix[:end], ()):
                for hole in group:
                    add(shorter, hole)
    return found


def validate_binding_uniqueness(config, templates, available_tiles=None) -> None:
    """Reject ambiguous templates and potential collisions, even on unchanged bindings."""
    items, errors = [], []
    for name, binding in config.texture_sets.items():
        if not binding.enabled:
            continue
        naming = binding.to_naming()
        if available_tiles is not None and name in available_tiles:
            udims = {uv_to_udim(u, v) for u, v in available_tiles[name]}
        else:
            udims = binding.tile_parts.keys() | binding.tile_size_log2.keys()
        for udim in sorted(udims) or [None]:
            for index, template in enumerate(templates):
                emitted = source_name_patterns(template, name, udim)
                patterns = _patterns(template, name, udim, naming=naming)
                items.extend(((name, udim, template), pattern) for pattern in patterns)
                # The matcher accepts more names than the preset emits for this Tile.
                for other, candidate in enumerate(templates):
                    if index == other:
                        continue
                    clash = next((p for p in emitted if pattern_matches_template(p, candidate, name, udim)), None)
                    if clash is not None:
                        errors.append(
                            f"{name} Tile {udim}: {clash.describe()} can match the same exported "
                            f"file: presets {template!r} and {candidate!r}")
    reported = set()
    for owner_a, pattern_a, owner_b, pattern_b in find_pattern_overlaps(items):
        if (owner_a, owner_b) not in reported:
            reported.add((owner_a, owner_b))
            errors.append(f"{pattern_a.describe()} and {pattern_b.describe()} can produce the "
                          f"same final name: produced by both {owner_a} and {owner_b}")
    if errors:
        raise NamingError("; ".join(errors))


def plan_outputs(files: dict[str, list[str]], templates: list[str],
                 namings: dict[str, TextureSetNaming]) -> dict[str, NamedOutput]:
    """Match each unique planned path once, preserving the output identity for publication."""
    result, errors, owners, seen = {}, [], {}, set()
    for texture_set, paths in files.items():
        naming = namings.get(texture_set)
        if naming is None:
            errors.append(f"{texture_set}: no naming configuration")
            continue
        naming.validate()
        for path in paths:
            basename = re.split(r"[/\\]", os.fspath(path))[-1]
            path_key = os.path.normpath(os.fspath(path).replace("\\", "/")).casefold()
            if path_key in seen:
                errors.append(f"{basename}: exported more than once")
                continue
            seen.add(path_key)
            try:
                output = _match_output(basename, templates, naming)
            except NamingError as exc:
                errors.append(str(exc))
                continue
            name = output.final_name
            key = name.casefold()
            if key in owners:
                errors.append(f"{name}: produced by both {owners[key]} and {basename}")
                continue
            owners[key] = basename
            result[path] = output
    if errors:
        raise NamingError("; ".join(errors))
    return result


def plan_names(files: dict[str, list[str]], templates: list[str],
               namings: dict[str, TextureSetNaming]) -> dict[str, str]:
    return {path: output.final_name for path, output in plan_outputs(files, templates, namings).items()}
