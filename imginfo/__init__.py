"""imginfo — report an image file's format and dimensions.

Reads the headers of PNG, JPEG, GIF, BMP, and WebP files using only the
Python standard library. No decoding, no dependencies — just the bytes
that describe the picture.
"""

import argparse
import json
import os
import struct
import sys

__version__ = "1.0.0"


class ImageError(ValueError):
    """Raised when a file is not a recognised image or its header is broken."""


def _u16be(data, offset):
    return struct.unpack_from(">H", data, offset)[0]


def _u32be(data, offset):
    return struct.unpack_from(">I", data, offset)[0]


def _u16le(data, offset):
    return struct.unpack_from("<H", data, offset)[0]


def _u32le(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def _i32le(data, offset):
    return struct.unpack_from("<i", data, offset)[0]


_PNG_COLOR_TYPES = {
    0: "grayscale",
    2: "truecolour",
    3: "indexed-colour",
    4: "grayscale+alpha",
    6: "truecolour+alpha",
}


def _parse_png(data):
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ImageError("not a PNG file")
    # First chunk must be IHDR: length (4) + type (4) + 13 bytes + CRC (4).
    length = _u32be(data, 8)
    if data[12:16] != b"IHDR" or length != 13:
        raise ImageError("PNG file has no IHDR chunk")
    if len(data) < 29:
        raise ImageError("truncated PNG header")
    width = _u32be(data, 16)
    height = _u32be(data, 20)
    bit_depth = data[24]
    color_type = data[25]
    interlace = data[28]
    if width == 0 or height == 0:
        raise ImageError("PNG file has zero width or height")
    details = {
        "bit_depth": bit_depth,
        "color_type": _PNG_COLOR_TYPES.get(color_type, "unknown (%d)" % color_type),
        "interlaced": bool(interlace),
    }
    return {"format": "PNG", "width": width, "height": height, "details": details}


def _parse_jpeg(data):
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ImageError("not a JPEG file")
    pos = 2
    while pos + 1 < len(data):
        if data[pos] != 0xFF:
            raise ImageError("corrupt JPEG marker at offset %d" % pos)
        marker = data[pos + 1]
        # Skip padding 0xFF bytes and standalone markers with no length.
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            pos += 2
            continue
        if pos + 4 > len(data):
            raise ImageError("truncated JPEG segment")
        seg_len = _u16be(data, pos + 2)
        if seg_len < 2 or pos + 2 + seg_len > len(data):
            raise ImageError("truncated JPEG segment")
        if marker in (0xC0, 0xC1, 0xC2):
            # SOF: precision (1), height (2), width (2), components (1).
            precision = data[pos + 4]
            height = _u16be(data, pos + 5)
            width = _u16be(data, pos + 7)
            components = data[pos + 9]
            if width == 0 or height == 0:
                raise ImageError("JPEG file has zero width or height")
            details = {
                "precision_bits": precision,
                "components": components,
                "progressive": marker in (0xC1, 0xC2),
            }
            return {"format": "JPEG", "width": width, "height": height,
                    "details": details}
        if marker == 0xDA:
            raise ImageError("JPEG scan data reached before any SOF marker")
        pos += 2 + seg_len
    raise ImageError("no SOF marker found in JPEG file")


def _parse_gif(data):
    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ImageError("not a GIF file")
    width = _u16le(data, 6)
    height = _u16le(data, 8)
    if width == 0 or height == 0:
        raise ImageError("GIF file has zero width or height")
    details = {
        "version": data[:6].decode("ascii"),
        "animated": b"NETSCAPE2.0" in data,
    }
    return {"format": "GIF", "width": width, "height": height, "details": details}


def _parse_bmp(data):
    if len(data) < 26 or data[:2] != b"BM":
        raise ImageError("not a BMP file")
    header_size = _u32le(data, 14)
    if header_size == 12:
        if len(data) < 26:
            raise ImageError("truncated BMP header")
        width = _u16le(data, 18)
        height = _u16le(data, 20)
        bit_depth = _u16le(data, 24)
    elif header_size in (40, 52, 56, 108, 124):
        if len(data) < 30:
            raise ImageError("truncated BMP header")
        width = abs(_i32le(data, 18))
        height = abs(_i32le(data, 22))
        bit_depth = _u16le(data, 28)
    else:
        raise ImageError("unsupported BMP header size %d" % header_size)
    if width == 0 or height == 0:
        raise ImageError("BMP file has zero width or height")
    details = {"bit_depth": bit_depth, "header_size": header_size}
    return {"format": "BMP", "width": width, "height": height, "details": details}


def _parse_webp(data):
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ImageError("not a WebP file")
    pos = 12
    while pos + 8 <= len(data):
        chunk_type = data[pos:pos + 4]
        chunk_size = _u32le(data, pos + 4)
        chunk = data[pos + 8:pos + 8 + chunk_size]
        if len(chunk) < chunk_size:
            raise ImageError("truncated WebP chunk")
        if chunk_type == b"VP8X":
            if len(chunk) < 10:
                raise ImageError("truncated VP8X chunk")
            width = (chunk[4] | (chunk[5] << 8) | (chunk[6] << 16)) + 1
            height = (chunk[7] | (chunk[8] << 8) | (chunk[9] << 16)) + 1
            details = {"encoding": "VP8X (lossless/lossy with alpha)"}
            return {"format": "WebP", "width": width, "height": height,
                    "details": details}
        if chunk_type == b"VP8L":
            if len(chunk) < 5 or chunk[0] != 0x2F:
                raise ImageError("truncated VP8L chunk")
            bits = chunk[1] | (chunk[2] << 8) | (chunk[3] << 16) | (chunk[4] << 24)
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            details = {"encoding": "VP8L (lossless)"}
            return {"format": "WebP", "width": width, "height": height,
                    "details": details}
        if chunk_type == b"VP8 ":
            if len(chunk) < 10 or chunk[3:6] != b"\x9d\x01\x2a":
                raise ImageError("truncated VP8 chunk")
            width = chunk[6] | ((chunk[7] & 0x3F) << 8)
            height = chunk[8] | ((chunk[9] & 0x3F) << 8)
            details = {"encoding": "VP8 (lossy)"}
            return {"format": "WebP", "width": width, "height": height,
                    "details": details}
        # Skip to the next chunk (chunks are padded to an even size).
        pos += 8 + chunk_size + (chunk_size % 2)
    raise ImageError("no VP8X, VP8L, or VP8 chunk found in WebP file")


_PARSERS = (
    (b"\x89PNG\r\n\x1a\n", _parse_png),
    (b"\xff\xd8", _parse_jpeg),
    (b"GIF8", _parse_gif),
    (b"BM", _parse_bmp),
    (b"RIFF", _parse_webp),
)


def inspect_bytes(data):
    """Return info about an image given its bytes.

    Result: {"format", "width", "height", "details"}.
    Raises ImageError for unknown or broken images.
    """
    if not data:
        raise ImageError("empty file")
    for magic, parser in _PARSERS:
        if data[:len(magic)] == magic:
            return parser(data)
    raise ImageError("unknown image format")


def inspect_path(path):
    """Return info about the image at ``path``; raises ImageError/OSError."""
    with open(path, "rb") as handle:
        return inspect_bytes(handle.read())


def _collect_paths(paths, recursive):
    collected = []
    for path in paths:
        if os.path.isdir(path):
            if not recursive:
                raise ImageError(
                    "%s is a directory (use --recursive to scan it)" % path)
            for root, _dirs, files in os.walk(path):
                for name in sorted(files):
                    collected.append(os.path.join(root, name))
        else:
            collected.append(path)
    return collected


def _format_text(path, info):
    details = info["details"]
    if info["format"] == "PNG":
        extra = "%d-bit %s%s" % (
            details["bit_depth"], details["color_type"],
            ", interlaced" if details["interlaced"] else "")
    elif info["format"] == "JPEG":
        extra = "%d-bit, %d component%s%s" % (
            details["precision_bits"], details["components"],
            "s" if details["components"] != 1 else "",
            ", progressive" if details["progressive"] else "")
    elif info["format"] == "GIF":
        extra = "%s%s" % (
            details["version"],
            ", animated" if details["animated"] else "")
    elif info["format"] == "BMP":
        extra = "%d-bit" % details["bit_depth"]
    elif info["format"] == "WebP":
        extra = details["encoding"]
    else:
        extra = ""
    return "%s: %s %d x %d%s" % (
        path, info["format"], info["width"], info["height"],
        (", " + extra) if extra else "")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="imginfo",
        description="Report the format and dimensions of image files.")
    parser.add_argument("paths", nargs="+", metavar="FILE",
                        help="image file(s) to inspect")
    parser.add_argument("--json", action="store_true",
                        help="print results as JSON")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="scan directories recursively")
    parser.add_argument("--version", action="version",
                        version="imginfo " + __version__)
    args = parser.parse_args(argv)

    try:
        targets = _collect_paths(args.paths, args.recursive)
    except ImageError as exc:
        print("imginfo: error: %s" % exc, file=sys.stderr)
        return 2
    if not targets:
        print("imginfo: error: no files to inspect", file=sys.stderr)
        return 2

    results = []
    failed = False
    for path in targets:
        try:
            info = inspect_path(path)
        except (ImageError, OSError) as exc:
            failed = True
            results.append({"path": path, "error": str(exc)})
        else:
            results.append({"path": path, **info})

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for result in results:
            if "error" in result:
                print("%s: error: %s" % (result["path"], result["error"]),
                      file=sys.stderr)
            else:
                print(_format_text(result["path"], result))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
