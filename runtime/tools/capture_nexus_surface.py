"""Export original guest pixels from the software Nexus heap, without redrawing.

The big-endian o32 layouts match native/nexus_graphics.c. Download the heap
with guest_console.py before running this tool. This captures a surface, not
the final composition of video, overlays, and other surfaces.
"""
import argparse
import json
from pathlib import Path
import struct


def surfaces(data):
    start = 12 + 2048 * 12
    if len(data) < 48 * 1024 * 1024 or struct.unpack_from(">I", data)[0] != 1:
        raise ValueError("not an initialized MIPSdvr Nexus heap")
    result = []
    for index in range(1024):
        offset = start + index * 60
        if not data[offset + 56]:
            continue
        format_id, palette_format, width, height = struct.unpack_from(">IIHH", data, offset)
        pixels, palette, pitch = struct.unpack_from(">III", data, offset + 44)
        if not width or not height or not pixels or pixels + pitch * height > len(data):
            raise ValueError(f"invalid active surface {index + 1}")
        result.append(dict(id=index + 1, format=format_id, width=width, height=height,
                           pixels=pixels, palette=palette, pitch=pitch))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("heap", type=Path)
    parser.add_argument("--surface", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = args.heap.read_bytes()
    catalog = surfaces(data)
    if args.surface is None:
        print(json.dumps(catalog, indent=2))
        return
    if not args.output or args.output.exists():
        parser.error("--surface needs a new --output path")
    item = next((item for item in catalog if item["id"] == args.surface), None)
    if not item or item["format"] not in (10, 11):
        parser.error("select an active ARGB8888/XRGB8888 surface from the catalog")
    from PIL import Image
    length = item["pitch"] * item["height"]
    pixels = data[item["pixels"]:item["pixels"] + length]
    image = Image.frombytes("RGBA", (item["width"], item["height"]), pixels,
                            "raw", "ARGB", item["pitch"], 1)
    if item["format"] == 11:
        image = image.convert("RGB")
    image.save(args.output)
    print(f"Captured original surface {item['id']}: {item['width']}x{item['height']} to {args.output}")


if __name__ == "__main__":
    main()
