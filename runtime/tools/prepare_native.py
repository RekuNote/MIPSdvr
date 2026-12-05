"""Prepare the native SDL client's local fonts and firmware resource tables."""
import json
import shutil
from pathlib import Path

from recover_guide import recover


ROOT = Path(__file__).resolve().parents[1]
LOCALE = ROOT / "research/decoded-locale/en_us_720p_domestic"
FIRMWARE = ROOT / "research/extracted/root"
GENERATED = ROOT / "generated"
FONT_DIR = ROOT / "assets/fonts"
TABLES = {
    "central": "com.tivo.encore.central.ResCentral",
    "ids": "com.tivo.encore.central.ResCentralMenuIds",
    "shows": "com.tivo.encore.myshows.ResMyShows",
    "layouts": "com.tivo.applib.templates.ResLayouts",
    "text": "com.tivo.applib.util.ResTextFormat",
    "colors": "com.tivo.applib.sharedassets.ResColor",
    "images": "com.tivo.applib.ResAppLibImages",
    "themes": "com.tivo.applib.screenthemes.ResScreenThemes",
    "common": "com.tivo.applib.sharedassets.ResCommon",
    "candy": "com.tivo.encore.discovery.ResCandy",
    "discovery": "com.tivo.encore.discovery.ResDiscovery",
}


def generate_text_tables():
    lines = ["#pragma once", "#include <map>", "#include <string>", "namespace te3resources {"]
    for table, name in TABLES.items():
        data = json.loads((LOCALE / (name + ".json")).read_text(encoding="utf-8-sig"))
        lines.append(f"inline const std::map<std::string, std::string> {table} = {{")
        for key, item in data.items():
            lines.append(f"    {{{json.dumps(key)}, {json.dumps(str(item['value']), ensure_ascii=False)}}},")
        lines.append("};")
    lines.append("}")
    (GENERATED / "resources.hpp").write_text("\n".join(lines) + "\n", encoding="utf-8")


def prepare_fonts_and_guide():
    fonts = {
        "encoreLight": FIRMWARE / "tvlib/font/haxe/HelveticaNeueLTPro-Lt-45-1.11.ttf",
        "encoreThin": FIRMWARE / "tvlib/font/haxe/LTe50257.ttf",
    }
    report = recover(FIRMWARE, FIRMWARE / "tvres/cablecardatsc2_TiVo/enUS")
    # The title of each SFNT font supplies its weight. The filenames are swapped.
    guide_fonts = report["layout"]["grid_fonts"]
    for name, field in zip(("guideLight", "guideThin"), guide_fonts, strict=True):
        asset = report["assets"][field["value"]]
        fonts[name] = FIRMWARE / asset["firmware_paths"][0]

    lines = ["#pragma once", "namespace te3resources {"]
    for name, source in fonts.items():
        shutil.copyfile(source, FONT_DIR / source.name)
        lines.append(f"inline constexpr const char* {name} = {json.dumps(source.name)};")
    lines.append(f"inline constexpr int guideRows = {report['layout']['grid_row_count']['value']};")
    lines.append("}")
    (GENERATED / "guide_resources.hpp").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    GENERATED.mkdir(exist_ok=True)
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    generate_text_tables()
    prepare_fonts_and_guide()
    print("Generated SDL resource tables and prepared four local fonts.")

