# /// script
# dependencies = ["fonttools[woff]==4.60.1"]
# ///
"""Refresh optional Font Awesome subsets with: uv run scripts/build/subset-icons.py."""

import re
from itertools import groupby
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

SRC = Path(__file__).resolve().parents[2] / "src"
VENDOR = SRC / "assets/vendor/fontawesome"


def referenced_codepoints():
    names = set()
    points = set()
    for path in SRC.rglob("*"):
        if path.suffix not in {".css", ".js", ".html"} or "vendor" in path.parts:
            continue
        text = path.read_text()
        names.update(re.findall(r"\bfa-[a-z0-9-]+", text))
        if path.suffix == ".css":
            matches = re.findall(r'''content:\s*['"]\\([0-9a-fA-F]{4,6})['"]''', text)
            points.update(int(code, 16) for code in matches)
    css = (VENDOR / "css/all.min.css").read_text()
    for selectors, code in re.findall(r'([^{}]+)\{content:"\\([0-9a-fA-F]+)"\}', css):
        if names.intersection(re.findall(r"\.(fa-[\w-]+)", selectors)):
            points.add(int(code, 16))
    return points


def unicode_ranges(points):
    spans = []
    for _, run in groupby(enumerate(sorted(points)), key=lambda item: item[1] - item[0]):
        values = [value for _, value in run]
        span = f"U+{values[0]:X}"
        if values[0] != values[-1]:
            span += f"-{values[-1]:X}"
        spans.append(span)
    return ",".join(spans)


def main():
    points = referenced_codepoints()
    rules = []
    for stem, family, weight in [
        ("fa-solid-900", "Free", 900),
        ("fa-brands-400", "Brands", 400),
        ("fa-regular-400", "Free", 400),
    ]:
        with TTFont(VENDOR / f"webfonts/{stem}.woff2", recalcTimestamp=False) as font:
            cmap = font.getBestCmap()
            all_points = set(cmap)
            # Keep Unicode aliases together. Rasterizers use them for script-specific hinting.
            glyphs = {cmap[code] for code in points & all_points}
            included = {code for code, glyph in cmap.items() if glyph in glyphs}
            if not included:
                raise ValueError(f"No matching glyphs for {stem}")
            subsetter = subset.Subsetter()
            subsetter.populate(unicodes=included)
            subsetter.subset(font)
            # The OFL reserves the upstream font name for the unmodified fonts.
            primary = "Portfolio Icons " + stem.split("-")[1].title()
            for record in font["name"].names:
                if record.nameID in {1, 3, 4, 6, 16}:
                    value = primary.replace(" ", "") if record.nameID == 6 else primary
                    record.string = value.encode(record.getEncoding())
            filename = f"portfolio-{stem.removeprefix('fa-')}.woff2"
            font.save(VENDOR / f"webfonts/{filename}")
        for source, chars in [(f"{stem}.woff2", all_points - included), (filename, included)]:
            rules.append(
                f'@font-face{{font-family:"Font Awesome 6 {family}";font-style:normal;'
                f'font-weight:{weight};font-display:swap;src:url(../webfonts/{source}) '
                f'format("woff2");unicode-range:{unicode_ranges(chars)}}}'
            )
    (VENDOR / "css/portfolio-subsets.min.css").write_text("\n".join(rules) + "\n")


if __name__ == "__main__":
    main()
