"""Stream-check Painter's non-interlaced PNG exports before touching any target."""

from __future__ import annotations

import hashlib
import struct
import zlib
from pathlib import Path

from .naming import validate_basename

_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}
_BLOCK = 256 * 1024


def _check_png(stream, size, is_current) -> str:
    digest = hashlib.sha256()

    def read(count):
        data = stream.read(count)
        if len(data) != count:
            raise ValueError("truncated PNG")
        digest.update(data)
        return data

    if read(8) != b"\x89PNG\r\n\x1a\n" or read(4) != struct.pack(">I", 13):
        raise ValueError("invalid PNG signature or header length")
    header = read(17)
    if header[:4] != b"IHDR" or read(4) != struct.pack(">I", zlib.crc32(header)):
        raise ValueError("invalid PNG header")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", header[4:])
    if not (0 < width <= 2048 and 0 < height <= 2048 and (width, height) == size):
        raise ValueError(f"unexpected PNG dimensions {width}x{height}, expected {size}")
    if depth not in (8, 16) or color not in _CHANNELS or compression or filtering or interlace:
        raise ValueError("unsupported PNG encoding")

    stride = 1 + width * _CHANNELS[color] * (depth // 8)
    decoded = 0
    palette = data_started = data_ended = False
    inflater = zlib.decompressobj()
    while True:
        if not is_current():
            raise ValueError("batch no longer current")
        length, kind = struct.unpack(">I4s", read(8))
        if length > 0x7fffffff or not kind.isalpha() or not kind[2:3].isupper():
            raise ValueError("invalid PNG chunk")
        crc = zlib.crc32(kind)
        if kind == b"IDAT":
            if data_ended:
                raise ValueError("nonconsecutive PNG image data")
            data_started = True
        elif kind == b"IEND":
            if length or not inflater.eof or decoded != stride * height:
                raise ValueError("incomplete PNG image data")
        elif kind == b"PLTE":
            if palette or data_started or color not in (2, 6) or not 0 < length <= 768 or length % 3:
                raise ValueError("invalid PNG palette")
            palette = True
        elif kind[:1].isupper():
            raise ValueError("unknown critical PNG chunk")
        elif data_started:
            data_ended = True

        while length:
            if not is_current():
                raise ValueError("batch no longer current")
            block = read(min(length, _BLOCK))
            length -= len(block)
            crc = zlib.crc32(block, crc)
            if kind != b"IDAT":
                continue
            while block:
                if not is_current():
                    raise ValueError("batch no longer current")
                raw = inflater.decompress(block, _BLOCK)
                # Each scanline starts with a filter byte, even across chunk boundaries.
                if (inflater.unused_data or decoded + len(raw) > stride * height
                        or max(raw[-decoded % stride::stride], default=0) > 4):
                    raise ValueError("invalid PNG image data")
                decoded += len(raw)
                block = inflater.unconsumed_tail
        if read(4) != struct.pack(">I", crc):
            raise ValueError("invalid PNG checksum")
        if kind == b"IEND":
            if stream.read(1):
                raise ValueError("extra bytes after PNG end")
            return digest.hexdigest()


def validate_images(staged: dict[str, str], expected_sizes: dict[str, tuple[int, int]],
                    is_current=lambda: True) -> dict[str, str]:
    """Return digests of the exact bytes validated, keyed by final name."""
    if not staged or staged.keys() != expected_sizes.keys():
        raise ValueError("empty or incomplete export")
    digests = {}
    for name, source in staged.items():
        validate_basename(name)
        path = Path(source)
        try:
            if (path.suffix.lower() != ".png" or Path(name).suffix.lower() != ".png"
                    or path.is_symlink() or not path.is_file()):
                raise ValueError("expected a regular PNG file")
            with path.open("rb") as stream:
                digests[name] = _check_png(stream, expected_sizes[name], is_current)
        except (OSError, ValueError, zlib.error) as exc:
            raise ValueError(f"{name}: {exc}") from exc
    return digests
