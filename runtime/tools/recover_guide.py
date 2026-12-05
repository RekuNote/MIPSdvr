"""Extract the Guide's resource bindings from the Premiere's original BRFs."""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path, PurePosixPath

from mips_elf import MipsElf
from parse_brf import FONT, RECT, parse


DOCUMENTS = {
    "TvGuideHd": (0x029E5924, 62, 102),
    "TvGuideHdBanner": (0x029E55D0, 0, 103),
    "TvHdGridGuideGutsBase": (0x02A3AEC8, 27, 64),
    "TvGuideHdTivoGuts": (0x029E5B6C, 32, 68),
    "TvGuideHdBaseWidget": (0x02A3AFF0, 0, 31),
    "TvGuideHdSkinStandard": (0x02A3BE40, 0, 51),
    "TvGuideHdSkinHighContrast": (0x02A3BE40, 0, 51),
}
ASSET = re.compile(rb"/(?:[A-Za-z0-9_.%+-]+/)*?[A-Za-z0-9_.%+-]+?\.(?:png|jpe?g|ttf|otf|bmp|pcm|gif|brf)", re.I)


def bindings(image, name, records):
    address, first_index, count = DOCUMENTS[name]
    by_index = {r["contract_index"]: r for r in records if r["contract_index"] is not None}
    table = {}
    for index, (descriptor, offset) in enumerate(
            struct.iter_unpack(">Hh", image.at(address, count * 4)), first_index):
        record = by_index.get(index)
        type_id = descriptor & 0x1FFF
        # FindArrayByContractId compares an array's element type.
        actual_type = record["type_id"] if record else None
        if record and actual_type == 0:
            actual_type = record["value"]["element_type"]
        if actual_type == type_id:
            table[offset] = {
                "contract_index": index,
                "type_id": type_id,
                "table_entry": hex(address + 4 * (index - first_index)),
                "brf_offset": record["offset"],
                "value": record["value"],
            }
    return table


def guide_layout(documents):
    guide = documents["TvGuideHd"]
    grid = documents["TvHdGridGuideGutsBase"]
    layout = {}

    def rectangle(label, member, instruction):
        field = guide[member]
        if field["type_id"] != RECT:
            raise ValueError(f"expected rectangle at Guide member {member:#x}")
        layout[label] = {"corners": field["value"]["corners"], "source_instruction": instruction,
                         "contract_index": field["contract_index"], "brf_offset": field["brf_offset"]}

    rectangle("grid_bounds", 0x1CC, "0x010d44f8")
    rectangle("tivo_guide_bounds", 0x1D0, "0x010d4588")
    banner = [guide[offset] for offset in (0x1D4, 0x1D8, 0x1DC, 0x1E0)]
    left, top, width, height = (field["value"] for field in banner)
    layout["banner_bounds"] = {
        "corners": [[left, top], [left + width, top + height]],
        "source_instruction": "0x010d9674",
        "contract_indices": [field["contract_index"] for field in banner],
    }
    layout["grid_row_count"] = {
        **grid[0x124], "source_instructions": ["0x015ce460", "0x015ce844"],
    }
    layout["grid_fonts"] = [
        {**grid[0x1C4], "source_instruction": "0x015ceb38"},
        {**grid[0x1C8], "source_instruction": "0x015ce854"},
    ]
    return layout


def references(record):
    value = record["value"]
    if isinstance(value, str):
        contents = value.encode("utf-8", errors="surrogateescape")
        return [(m.group().decode("ascii"), "string", record["offset"]) for m in ASSET.finditer(contents)]
    if record["type_id"] == FONT:
        url = value["font"].get("url")
        return [(url, "font", value["payload_offset"])] if url and ASSET.fullmatch(url.encode("utf-8")) else []
    if isinstance(value, dict) and "payload_hex" in value:
        return [(m.group().decode("ascii"), "embedded path", value["payload_offset"] + m.start())
                for m in ASSET.finditer(bytes.fromhex(value["payload_hex"]))]
    return []


def inventory_asset(root, locale, url):
    parts = PurePosixPath(url).parts[1:]
    if not parts or ".." in parts:
        return {}
    candidates = [directory.joinpath(*parts) for directory in (locale, root / "tvres/common", root)]
    matches = [path for path in candidates if path.is_file()]
    if not matches:
        return {}
    result = {"firmware_paths": [path.relative_to(root).as_posix() for path in matches]}
    if matches[0].suffix.lower() == ".png":
        with matches[0].open("rb") as asset:
            header = asset.read(24)
        if header[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and len(header) == 24:
            result["pixel_size"] = struct.unpack_from(">II", header, 16)
    if matches[0].suffix.lower() in (".ttf", ".otf"):
        result["sha256"] = hashlib.sha256(matches[0].read_bytes()).hexdigest()
    return result


def recover(root, locale):
    from probe_tivo_lexer import TIVOAPP_SHA256

    binary = (root / "tvbin/tivoapp").read_bytes()
    if hashlib.sha256(binary).hexdigest() != TIVOAPP_SHA256:
        raise ValueError("the Guide binding table addresses are specific to the IDA-traced tivoapp")
    image = MipsElf(binary)
    files = set((locale / "atlas_video/ui/Guide").glob("*.brf"))
    for name in DOCUMENTS:
        paths = list(locale.rglob(f"{name}.brf"))
        if len(paths) != 1:
            raise ValueError(f"expected one {name}.brf under {locale}")
        files.add(paths[0])
    documents = {}
    assets = {}
    tables = {}
    for path in sorted(files):
        source = path.relative_to(root).as_posix()
        document = parse(path.read_bytes())
        documents[source] = document
        if path.stem in DOCUMENTS:
            table = bindings(image, path.stem, document["records"])
            tables[path.stem] = table
            document["member_bindings"] = {hex(offset): value for offset, value in table.items()}
        for record in document["records"]:
            for url, form, offset in references(record):
                if url not in assets:
                    assets[url] = {**inventory_asset(root, locale, url), "references": []}
                assets[url]["references"].append({
                    "brf": source, "contract_index": record["contract_index"],
                    "record": record["resource_id"], "offset": offset, "form": form,
                })
    return {"layout": guide_layout(tables), "assets": dict(sorted(assets.items())),
            "documents": documents}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="extracted Premiere root filesystem")
    cli.add_argument("--locale", default="cablecardatsc2_TiVo/enUS", help="path under tvres")
    cli.add_argument("-o", "--output", type=Path, required=True)
    args = cli.parse_args()
    report = recover(args.root, args.root / "tvres" / args.locale)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    resolved = sum("firmware_paths" in item for item in report["assets"].values())
    print(f"{len(report['documents'])} BRFs, {resolved}/{len(report['assets'])} asset paths resolved")


if __name__ == "__main__":
    main()

