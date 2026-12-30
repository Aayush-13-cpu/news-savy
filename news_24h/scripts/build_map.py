#!/usr/bin/env python3
"""One-off: (re)build the globe's map data in news_24h/sources/map/ (needs shapely, not used by the daily run).

build_map.py <dir>   with def.geojson, nep.geojson (Natural Earth 10m admin_0_countries, default and Nepal view),
                     places.geojson (10m populated_places_simple) and world.jpg (NASA Blue Marble, 21600x10800)
Writes world.jpg (graded), nations.json (outlines, label point, towns) and flags/<iso>.png (flagcdn). All public domain.
Borders: Natural Earth's lines, except Crimea in Ukraine, the Golan Heights in Syria, Western Sahara apart, Nepal with Kalapani.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import shape
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import fetch_engine  # noqa: E402


def grade(path, out):
    """Brighter sea and richer land than the raw mosaic, which is nearly black over deep water."""
    img = cv2.imread(str(path))
    for y in range(0, img.shape[0], 1080):
        a = img[y:y + 1080].astype(np.float32) / 255
        grey = a.mean(axis=2, keepdims=True)
        sea = np.clip((a[..., :1] - a[..., 2:]) * 6, 0, 1)
        land = np.clip((grey + (a - grey) * 1.4), 0, 1) ** 0.74
        water = np.clip(a ** 0.72 * np.array([1.12, 0.95, 0.55], np.float32), 0, 1)
        img[y:y + 1080] = np.clip((land * (1 - sea) + water * sea) * 255, 0, 255)
    cv2.imwrite(str(out), img, [cv2.IMWRITE_JPEG_QUALITY, 85])


def main():
    src, out = Path(sys.argv[1]), HERE / "sources/map"
    (out / "flags").mkdir(parents=True, exist_ok=True)
    load = lambda n: {f["properties"]["ADM0_A3"]: f for f in json.loads((src / n).read_text(encoding="utf-8"))["features"]}
    base, nepal = load("def.geojson"), load("nep.geojson")
    geo = {a: shape(f["geometry"]).buffer(0) for a, f in base.items()}
    view = lambda a: shape(nepal[a]["geometry"]).buffer(0)
    for wins, loses in (("NPL", "IND"), ("UKR", "RUS"), ("SYR", "ISR")):
        geo[wins] = view(wins)
        geo[loses] = geo[loses].difference(geo[wins])
    geo["MAR"], geo["SAH"], geo["CYP"], geo["SOM"] = view("MAR"), view("SAH"), view("CYP"), view("SOM")
    towns = {}
    for f in json.loads((src / "places.geojson").read_text(encoding="utf-8"))["features"]:
        p = f["properties"]
        towns.setdefault(p["adm0_a3"], []).append((-p["adm0cap"], -p["pop_max"], p["name"], round(p["longitude"], 3), round(p["latitude"], 3)))
    nations, aliases = {}, json.loads((HERE / "sources/nations.json").read_text(encoding="utf-8"))
    for a3, g in geo.items():
        iso = base[a3]["properties"]["ISO_A2_EH"] if a3 in base else nepal[a3]["properties"]["ISO_A2_EH"]
        if a3 == "SAH":
            iso = "EH"
        if iso not in aliases or iso in nations:
            continue
        parts = sorted(getattr(g, "geoms", [g]), key=lambda p: -p.area)
        main_part = parts[0]
        near = [p for p in parts if p.area > 0.03 * main_part.area and p.centroid.distance(main_part) < 12]
        box = unary_union(near).bounds
        rings = [[[round(x, 3), round(y, 3)] for x, y in p.simplify(0.008).exterior.coords] for p in parts if p.area > 0.002 or p is main_part]
        spot = main_part.representative_point() if not main_part.contains(main_part.centroid) else main_part.centroid
        nations[iso] = {"name": aliases[iso][0] if iso != "GE" else "Georgia", "center": [round(spot.x, 2), round(spot.y, 2)], "box": [round(v, 2) for v in box],
                        "rings": rings, "towns": [[n, x, y] for _, _, n, x, y in sorted(towns.get(a3, []))[:40]]}
    missing = set(aliases) - set(nations)
    assert not missing, f"no outline for {missing}"
    (out / "nations.json").write_text(json.dumps(nations, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    def flag(iso):
        path = out / f"flags/{iso}.png"
        if not path.is_file():
            path.write_bytes(fetch_engine.fetch(f"https://flagcdn.com/w640/{iso.lower()}.png", None, wayback_fallback=False)["content"])
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(flag, nations))
    grade(src / "world.jpg", out / "world.jpg")
    print(f"{len(nations)} nations, {(out / 'nations.json').stat().st_size >> 10} KB outlines, {(out / 'world.jpg').stat().st_size >> 20} MB map")


if __name__ == "__main__":
    main()
