"""Tests for imginfo — minimal valid images are built byte-by-byte here."""

import json
import struct
import zlib

import pytest

from imginfo import ImageError, inspect_bytes, inspect_path, main


# ---------------------------------------------------------------- helpers

def make_png(width=800, height=600, bit_depth=8, color_type=2, interlace=0):
    ihdr_data = struct.pack(">IIBBBBB", width, height, bit_depth,
                            color_type, 0, 0, interlace)
    ihdr = (struct.pack(">I", 13) + b"IHDR" + ihdr_data
            + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF))
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(
        ">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + ihdr + iend


def _jpeg_segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def make_jpeg(width=1920, height=1080, progressive=False, components=3):
    sof_payload = struct.pack(">BHHB", 8, height, width, components)
    for _ in range(components):
        sof_payload += bytes([1, 0x11, 0])
    app0 = _jpeg_segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    sof_seg = _jpeg_segment(0xC2 if progressive else 0xC0, sof_payload)
    return b"\xff\xd8" + app0 + sof_seg + b"\xff\xd9"


def make_gif(width=320, height=240, version=b"GIF89a", animated=False):
    data = version + struct.pack("<HHBBB", width, height, 0x70, 0, 0)
    if animated:
        data += (b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00")
    return data + b"\x3b"


def make_bmp(width=640, height=480, bit_depth=24, core_header=False):
    if core_header:
        header = struct.pack("<IHHHH", 12, width, height, 1, bit_depth)
        offset = 14 + 12
    else:
        header = struct.pack("<IiiHHIIIIII", 40, width, height, 1, bit_depth,
                             0, 0, 2835, 2835, 0, 0)
        offset = 14 + 40
    file_header = b"BM" + struct.pack("<IHHI", offset, 0, 0, offset)
    return file_header + header


def _webp_chunk(chunk_type, payload):
    data = chunk_type + struct.pack("<I", len(payload)) + payload
    if len(payload) % 2:
        data += b"\x00"
    return data


def _webp_file(*chunks):
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def make_webp_vp8x(width=512, height=256):
    payload = (b"\x00\x00\x00\x00"
               + bytes([(width - 1) & 0xFF, ((width - 1) >> 8) & 0xFF,
                        ((width - 1) >> 16) & 0xFF,
                        (height - 1) & 0xFF, ((height - 1) >> 8) & 0xFF,
                        ((height - 1) >> 16) & 0xFF]))
    return _webp_file(_webp_chunk(b"VP8X", payload))


def make_webp_vp8l(width=100, height=50):
    bits = (width - 1) | ((height - 1) << 14)
    payload = b"\x2f" + struct.pack("<I", bits)
    return _webp_file(_webp_chunk(b"VP8L", payload))


def make_webp_vp8(width=320, height=180):
    payload = (b"\x00\x00\x00\x9d\x01\x2a"
               + struct.pack("<H", width) + struct.pack("<H", height))
    return _webp_file(_webp_chunk(b"VP8 ", payload))


# ---------------------------------------------------------------- PNG

def test_png_baseline():
    info = inspect_bytes(make_png())
    assert info == {"format": "PNG", "width": 800, "height": 600,
                    "details": {"bit_depth": 8, "color_type": "truecolour",
                                "interlaced": False}}


def test_png_grayscale_interlaced():
    info = inspect_bytes(make_png(64, 32, bit_depth=1, color_type=0, interlace=1))
    assert info["format"] == "PNG"
    assert info["width"] == 64 and info["height"] == 32
    assert info["details"]["color_type"] == "grayscale"
    assert info["details"]["interlaced"] is True


def test_png_indexed_and_alpha_types():
    assert inspect_bytes(make_png(color_type=3))["details"]["color_type"] == "indexed-colour"
    assert inspect_bytes(make_png(color_type=6))["details"]["color_type"] == "truecolour+alpha"


def test_png_truncated_header():
    with pytest.raises(ImageError):
        inspect_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 10)


def test_png_zero_dimension():
    with pytest.raises(ImageError):
        inspect_bytes(make_png(0, 600))


def test_png_bad_signature():
    with pytest.raises(ImageError):
        inspect_bytes(b"\x89PNG\r\n\x1a\n".replace(b"P", b"Q") + b"\x00" * 30)


# ---------------------------------------------------------------- JPEG

def test_jpeg_baseline():
    info = inspect_bytes(make_jpeg())
    assert info["format"] == "JPEG"
    assert info["width"] == 1920 and info["height"] == 1080
    assert info["details"]["components"] == 3
    assert info["details"]["progressive"] is False


def test_jpeg_progressive_and_grayscale():
    info = inspect_bytes(make_jpeg(100, 50, progressive=True, components=1))
    assert info["details"]["progressive"] is True
    assert info["details"]["components"] == 1


def test_jpeg_padding_and_rst_markers_skipped():
    # 0xFF padding bytes + a restart marker before SOF must not break parsing.
    data = (b"\xff\xd8" + b"\xff\xff\xff" + b"\xff\xd0"
            + _jpeg_segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
            + _jpeg_segment(0xC0, struct.pack(">BHHB", 8, 10, 20, 1) + bytes([1, 0x11, 0]))
            + b"\xff\xd9")
    info = inspect_bytes(data)
    assert (info["width"], info["height"]) == (20, 10)


def test_jpeg_sos_before_sof_is_error():
    data = b"\xff\xd8" + _jpeg_segment(0xDA, b"\x01\x02\x03")
    with pytest.raises(ImageError):
        inspect_bytes(data)


def test_jpeg_no_sof_is_error():
    data = b"\xff\xd8" + _jpeg_segment(0xE0, b"JFIF\x00") + b"\xff\xd9"
    with pytest.raises(ImageError):
        inspect_bytes(data)


def test_jpeg_truncated_segment():
    data = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    with pytest.raises(ImageError):
        inspect_bytes(data)


# ---------------------------------------------------------------- GIF

def test_gif89a():
    info = inspect_bytes(make_gif())
    assert info == {"format": "GIF", "width": 320, "height": 240,
                    "details": {"version": "GIF89a", "animated": False}}


def test_gif87a_and_animated():
    info = inspect_bytes(make_gif(10, 10, version=b"GIF87a"))
    assert info["details"]["version"] == "GIF87a"
    assert inspect_bytes(make_gif(animated=True))["details"]["animated"] is True


def test_gif_truncated():
    with pytest.raises(ImageError):
        inspect_bytes(b"GIF89a\x10")


# ---------------------------------------------------------------- BMP

def test_bmp_info_header():
    info = inspect_bytes(make_bmp())
    assert info["format"] == "BMP"
    assert (info["width"], info["height"]) == (640, 480)
    assert info["details"]["bit_depth"] == 24


def test_bmp_core_header():
    info = inspect_bytes(make_bmp(100, 80, bit_depth=8, core_header=True))
    assert (info["width"], info["height"]) == (100, 80)
    assert info["details"]["bit_depth"] == 8


def test_bmp_negative_height_is_top_down():
    data = bytearray(make_bmp(64, 48))
    struct.pack_into("<i", data, 22, -48)
    info = inspect_bytes(bytes(data))
    assert info["height"] == 48


def test_bmp_bad_header_size():
    data = bytearray(make_bmp())
    struct.pack_into("<I", data, 14, 99)
    with pytest.raises(ImageError):
        inspect_bytes(bytes(data))


# ---------------------------------------------------------------- WebP

def test_webp_vp8x():
    info = inspect_bytes(make_webp_vp8x())
    assert info["format"] == "WebP"
    assert (info["width"], info["height"]) == (512, 256)


def test_webp_vp8l():
    info = inspect_bytes(make_webp_vp8l())
    assert (info["width"], info["height"]) == (100, 50)
    assert "lossless" in info["details"]["encoding"]


def test_webp_vp8_lossy():
    info = inspect_bytes(make_webp_vp8())
    assert (info["width"], info["height"]) == (320, 180)
    assert "lossy" in info["details"]["encoding"]


def test_webp_no_vp8_chunk():
    with pytest.raises(ImageError):
        inspect_bytes(_webp_file(_webp_chunk(b"EXIF", b"\x00\x00")))


def test_webp_truncated_chunk():
    data = b"RIFF" + struct.pack("<I", 100) + b"WEBP" + b"VP8X" + struct.pack("<I", 10) + b"\x00\x00"
    with pytest.raises(ImageError):
        inspect_bytes(data)


# ---------------------------------------------------------------- generic

def test_empty_and_unknown():
    with pytest.raises(ImageError):
        inspect_bytes(b"")
    with pytest.raises(ImageError):
        inspect_bytes(b"hello, this is a text file, not an image")


def test_inspect_path(tmp_path):
    path = tmp_path / "test.png"
    path.write_bytes(make_png(12, 34))
    assert inspect_path(str(path))["width"] == 12


def test_inspect_path_missing(tmp_path):
    with pytest.raises(OSError):
        inspect_path(str(tmp_path / "nope.jpg"))


# ---------------------------------------------------------------- CLI

def test_cli_text_output(tmp_path, capsys):
    path = tmp_path / "a.png"
    path.write_bytes(make_png(800, 600))
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "a.png: PNG 800 x 600, 8-bit truecolour" in out


def test_cli_json_output(tmp_path, capsys):
    path = tmp_path / "a.jpg"
    path.write_bytes(make_jpeg(40, 30))
    assert main([str(path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result[0]["format"] == "JPEG"
    assert result[0]["width"] == 40 and result[0]["height"] == 30


def test_cli_multiple_files_mixed(tmp_path, capsys):
    good = tmp_path / "good.gif"
    good.write_bytes(make_gif(5, 5))
    bad = tmp_path / "bad.txt"
    bad.write_text("not an image")
    assert main([str(good), str(bad)]) == 1
    captured = capsys.readouterr()
    assert "good.gif: GIF 5 x 5" in captured.out
    assert "bad.txt: error" in captured.err


def test_cli_missing_file(tmp_path, capsys):
    assert main([str(tmp_path / "gone.png")]) == 1
    assert "error" in capsys.readouterr().err


def test_cli_directory_needs_recursive(tmp_path, capsys):
    assert main([str(tmp_path)]) == 2
    assert "directory" in capsys.readouterr().err


def test_cli_recursive(tmp_path, capsys):
    sub = tmp_path / "pics"
    sub.mkdir()
    (sub / "one.png").write_bytes(make_png(1, 1))
    (sub / "two.jpg").write_bytes(make_jpeg(2, 2))
    assert main([str(tmp_path), "--recursive"]) == 0
    out = capsys.readouterr().out
    assert "one.png: PNG 1 x 1" in out
    assert "two.jpg: JPEG 2 x 2" in out


def test_cli_no_args_is_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2
