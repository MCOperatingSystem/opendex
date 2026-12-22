# SPDX-License-Identifier: GPL-3.0-or-later
"""The small preview picture Blender saves inside a .blend file."""
import gzip
import io
import struct


def _unzstd(f):
    try:
        from compression import zstd          # Python 3.14
        return zstd.ZstdFile(f)
    except ImportError:
        pass
    try:
        import zstandard
        return zstandard.ZstdDecompressor().stream_reader(f, read_across_frames=True)
    except ImportError:
        return None


def thumbnail(path):
    """(width, height, RGBA bytes top row first), or None."""
    try:
        with open(path, "rb") as raw:
            magic = raw.read(4)
            raw.seek(0)
            f = raw
            if magic[:2] == b"\x1f\x8b":
                f = gzip.GzipFile(fileobj=raw)
            elif magic == b"\x28\xb5\x2f\xfd":
                f = _unzstd(raw)
                if f is None:
                    return None
            return _read(f)
    except (OSError, EOFError, ValueError, struct.error):
        return None
    except Exception:                          # the zstd module has its own error class
        return None


def _exactly(f, n):
    out = io.BytesIO()
    while n:
        part = f.read(min(n, 1 << 20))
        if not part:
            raise EOFError
        out.write(part)
        n -= len(part)
    return out.getvalue()


def _read(f):
    head = _exactly(f, 12)
    if head[:7] != b"BLENDER":
        return None
    if head[7:8].isdigit():                    # Blender 5: BLENDER17-01v0500
        _exactly(f, int(head[7:9]) - 12)
        end, block, size_at = "<", 32, (16, "q")
    else:
        end = "<" if head[8:9] == b"v" else ">"
        block, size_at = (24 if head[7:8] == b"-" else 20), (4, "i")
    for _ in range(16):                        # it's one of the first blocks
        b = _exactly(f, block)
        size = struct.unpack_from(end + size_at[1], b, size_at[0])[0]
        if b[:4] in (b"ENDB", b"DNA1") or not 0 <= size < 64 << 20:
            return None
        data = _exactly(f, size)
        if b[:4] == b"TEST":
            w, h = struct.unpack_from(end + "2i", data)
            if not (0 < w <= 2048 and 0 < h <= 2048) or len(data) < 8 + w * h * 4:
                return None
            row = w * 4
            pix = data[8:8 + row * h]
            return w, h, b"".join(pix[y * row:(y + 1) * row] for y in range(h - 1, -1, -1))
    return None
