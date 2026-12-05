"""Read Cylon BRF resources from TiVo Premiere firmware."""
import argparse
import hashlib
import json
from pathlib import Path


MAGIC = bytes.fromhex("0abf0001")
# Type 22 uses a length-prefixed string in the Premiere image. Its semantic
# name is unknown, so the numeric ID is retained.
STRING_TYPES = {4, 22}
POINT, RECT, FONT = 125, 126, 19


class BrfError(ValueError):
    pass


class Reader:
    def __init__(self, data, base=0):
        self.data = data
        self.base = base
        self.pos = 0

    @property
    def offset(self):
        return self.base + self.pos

    @property
    def remaining(self):
        return len(self.data) - self.pos

    def error(self, message):
        return BrfError(f"0x{self.offset:x}: {message}")

    def take(self, size):
        if not 0 <= size <= self.remaining:
            raise self.error(f"invalid read length {size} with {self.remaining} bytes remaining")
        start = self.pos
        self.pos += size
        return self.data[start:self.pos]

    def integer(self):
        first = self.take(1)[0]
        value = first & 0x3F
        current = first
        for _ in range(4):
            if not current & 0x80:
                break
            current = self.take(1)[0]
            value = (value << 7) | (current & 0x7F)
        limit = 0x80000000 if first & 0x40 else 0x7FFFFFFF
        if current & 0x80 or value > limit:
            raise self.error("integer outside the signed 32-bit range")
        return -value if first & 0x40 else value

    def natural(self, label):
        value = self.integer()
        if value < 0:
            raise self.error(f"negative {label} ({value})")
        return value

    def block(self):
        size = self.natural("block size")
        offset = self.offset
        return Reader(self.take(size), offset)

    def string(self):
        return self.block().data.decode("utf-8", errors="surrogateescape")


def read_fixed(reader, type_id):
    if type_id == 1:
        value = reader.take(1)[0]
        if value not in (0, 1):
            raise reader.error(f"invalid boolean {value}")
        return bool(value)
    if type_id == 2:
        return reader.integer()
    if type_id == 3:
        return "0x" + reader.take(4).hex()
    return reader.string()


def decode_plugin(type_id, payload):
    result = {"payload_offset": payload.base, "payload_hex": payload.data.hex()}
    if type_id not in (POINT, RECT, FONT):
        return result

    # The plugin starts with a field presence bitmap, seven bits per byte.
    flags = 0
    for shift in range(0, 35, 7):
        byte = payload.take(1)[0] if payload.remaining else 0
        for bit in range(7):
            flags |= bool(byte & (0x40 >> bit)) << (shift + bit)
        if not byte & 0x80:
            break
        if not payload.remaining:
            raise payload.error("truncated field bitmap")
    else:
        raise payload.error("field bitmap exceeds five bytes")

    if type_id == POINT:
        result["point"] = [payload.integer() if flags & (1 << bit) else 0 for bit in range(2)]
    elif type_id == RECT:
        result["point_ids"] = [payload.integer() if flags & (1 << bit) else None for bit in range(2)]
    else:
        result["font"] = {}
        fields = ("url", "size", "style_bit_2", "style_bit_1", "style_bit_8", "style_bit_4", "encoding")
        for bit, name in enumerate(fields):
            if flags & (1 << bit):
                result["font"][name] = payload.string() if bit == 0 else payload.integer()
    if payload.remaining:
        raise payload.error(f"{payload.remaining} unconsumed bytes in plugin {type_id}")
    return result


def read_definition(reader, type_id):
    if type_id in (1, 2, 3) or type_id in STRING_TYPES:
        return read_fixed(reader, type_id)
    if type_id == 0:
        element_type = reader.natural("array element type")
        count = reader.natural("array size")
        if count > reader.remaining:
            raise reader.error(f"array with {count} entries cannot fit")
        if element_type in (1, 2, 3) or element_type in STRING_TYPES:
            return {"element_type": element_type,
                    "items": [read_fixed(reader, element_type) for _ in range(count)]}
        # Object arrays store IDs of definitions read with ReadResource.
        return {"element_type": element_type,
                "resource_ids": [reader.integer() for _ in range(count)]}
    return decode_plugin(type_id, reader.block())


def parse(data):
    reader = Reader(data)
    if reader.take(4) != MAGIC:
        raise reader.error("expected Cylon BRF v1 magic 0x0abf0001")
    count = reader.natural("resource count")
    if count > reader.remaining // 3:
        raise reader.error(f"{count} resources cannot fit")
    records = []
    for resource_id in range(count):
        offset = reader.offset
        tag = reader.natural("resource tag")
        if tag not in (1, 2):
            raise reader.error(f"unknown resource tag {tag}")
        contract_index = reader.natural("contract index") if tag == 2 else None
        type_id = reader.natural("type ID")
        value = read_definition(reader, type_id)
        records.append({"resource_id": resource_id, "offset": offset, "size": reader.offset - offset,
                        "contract_index": contract_index, "type_id": type_id, "value": value})
    if reader.remaining:
        raise reader.error(f"{reader.remaining} bytes follow the last resource")
    for record in records:
        if record["type_id"] == RECT:
            value = record["value"]
            value["corners"] = []
            for point_id in value["point_ids"]:
                if point_id is None:
                    value["corners"].append([0, 0])
                elif 0 <= point_id < record["resource_id"] and records[point_id]["type_id"] == POINT:
                    value["corners"].append(records[point_id]["value"]["point"])
                else:
                    raise BrfError(f"0x{record['offset']:x}: invalid point resource ID {point_id}")
    return {"version": 1, "sha256": hashlib.sha256(data).hexdigest(), "records": records}


def scan(root):
    results = {"files": 0, "resources": 0, "errors": []}
    for path in sorted(root.rglob("*.brf")):
        results["files"] += 1
        try:
            results["resources"] += len(parse(path.read_bytes())["records"])
        except (BrfError, OSError) as exc:
            results["errors"].append(f"{path.relative_to(root)}: {exc}")
    if not results["files"]:
        results["errors"].append(f"{root}: no BRF files found")
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path, help="BRF file or directory for recursive verification")
    cli.add_argument("-o", "--output", type=Path)
    args = cli.parse_args()
    try:
        result = scan(args.source) if args.source.is_dir() else parse(args.source.read_bytes())
        report = json.dumps(result, indent=2) + "\n"
        if args.output:
            args.output.write_text(report, encoding="utf-8")
        else:
            print(report, end="")
        return bool(result.get("errors"))
    except (BrfError, OSError) as exc:
        cli.exit(1, f"{args.source}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

