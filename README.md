# imginfo

Report an image file's format and dimensions — PNG, JPEG, GIF, BMP, and
WebP — by reading its header bytes. Pure Python standard library, no
dependencies, no decoding.

## Install

```sh
pip install .
```

## Usage

```sh
imginfo photo.png
imginfo photo.png screenshot.jpg logo.webp
imginfo images/ --recursive
imginfo photo.png --json
```

Example output:

```text
photo.png: PNG 800 x 600, 8-bit truecolour
screenshot.jpg: JPEG 1920 x 1080, 8-bit, 3 components
logo.webp: WebP 512 x 512, VP8L (lossless)
```

A file that is not a recognised image (or is missing) is reported as an
error and the exit code becomes 1; the other files are still inspected.
Use `--json` for machine-readable output (one object per file, with an
`error` field instead of dimensions when a file cannot be read).

## Supported formats

| Format | What is reported |
| ------ | ---------------- |
| PNG | Width, height, bit depth, colour type, interlacing |
| JPEG | Width, height, precision, component count, progressive or baseline |
| GIF | Width, height, version (87a/89a), animated or still |
| BMP | Width, height, bit depth |
| WebP | Width, height, encoding (VP8 lossy, VP8L lossless, VP8X) |

## Tests

```sh
python -m pytest -q
```
