"""Pack identical UV islands into a fixed square atlas for a static free Cube project."""
import argparse
import copy
import json
import math
from pathlib import Path

from PIL import Image

from colorwork import decode, png_source, read, scene, write_new


def bitmaps(texture):
    yield texture["source"]
    for layer in texture.get("layers", []):
        yield layer["data_url"]


def enabled_faces(model):
    for cube in model["elements"]:
        for face in cube["faces"].values():
            if face.get("texture") is not None:
                yield face


def check(model, size):
    scene(model)
    texture = model["textures"][0]
    dims = (size, size)
    if tuple(model["resolution"][k] for k in ("width", "height")) != dims:
        raise ValueError("Project resolution differs from the delivery size")
    for a, b in (("width", "height"), ("uv_width", "uv_height")):
        if (texture.get(a, size), texture.get(b, size)) != dims:
            raise ValueError("Texture or UV dimensions differ from the delivery size")
    images = [decode(data) for data in bitmaps(texture)]
    if any(im.size != dims for im in images):
        raise ValueError("Embedded PNG or editable layer has a different size")
    for layer in texture.get("layers", []):
        if (layer.get("width", size), layer.get("height", size)) != dims:
            raise ValueError("Layer dimensions differ from its PNG")
    faces = 0
    for f in enabled_faces(model):
        uv = f["uv"]
        if f["texture"] not in (0, "0", texture.get("uuid")) or len(uv) != 4:
            raise ValueError("Unresolved texture or UV")
        if not all(math.isfinite(v) and 0 <= v <= size for v in uv):
            raise ValueError("UV leaves the delivery atlas")
        if uv[0] == uv[2] or uv[1] == uv[3]:
            raise ValueError("Enabled face has a zero-area UV")
        faces += 1
    return dict(size=list(dims), cubes=len(model["elements"]), faces=faces,
                layers=len(images)-1, atlas_colours=sum(c[3] > 0 for _, c in images[0].getcolors(size*size)))


def pack(model, size):
    scene(model)
    result = copy.deepcopy(model)
    tex = result["textures"][0]
    images = [decode(s) for s in bitmaps(tex)]
    if any(i.size != images[0].size for i in images):
        raise ValueError("Flatten or align layers of different sizes on a working copy")
    for layer in tex.get("layers", []):
        if layer.get("offset", [0, 0]) != [0, 0] or layer.get("scale", [1, 1]) != [1, 1]:
            raise ValueError("Transformed layers require native flattening on a working copy")
    uvw = tex.get("uv_width") or result["resolution"]["width"]
    uvh = tex.get("uv_height") or result["resolution"]["height"]
    sx, sy = images[0].width / uvw, images[0].height / uvh
    tiles, uses = {}, []
    cache = {}
    for face in enabled_faces(result):
        uv = tuple(face["uv"])
        if uv not in cache:
            u, v, U, V = [uv[0]*sx, uv[1]*sy, uv[2]*sx, uv[3]*sy]
            x, y = math.floor(min(u, U)), math.floor(min(v, V))
            X, Y = math.ceil(max(u, U)), math.ceil(max(v, V))
            if x < 0 or y < 0 or X > images[0].width or Y > images[0].height or u == U or v == V:
                raise ValueError("Invalid source UV")
            patches = [i.crop((x, y, X, Y)) for i in images]
            solid = all(all(lo == hi for lo, hi in p.getextrema()) for p in patches)
            if solid:
                patches = [p.crop((0, 0, 1, 1)) for p in patches]
                local = (.125, .125, .875, .875)
            else:
                local = (u-x, v-y, U-x, V-y)
            key = (patches[0].size, tuple(p.tobytes() for p in patches))
            if key not in tiles:
                tiles[key] = patches
            cache[uv] = key, local
        uses.append((face, *cache[uv]))
    occupied = [bytearray(size) for _ in range(size)]
    output = [Image.new("RGBA", (size, size)) for _ in images]
    placement = {}
    for key, patches in sorted(tiles.items(), key=lambda item: (-item[0][0][1], -item[0][0][0])):
        w, h = patches[0].size
        slot = next(((x, y) for y in range(size-h+1) for x in range(size-w+1)
                     if all(not any(row[x:x+w]) for row in occupied[y:y+h])), None)
        if slot is None:
            raise ValueError(f"Cannot fit all layers losslessly in {size}x{size}. Redraw or share colour and motif tiles at the requested size.")
        x, y = slot
        for row in occupied[y:y+h]:
            row[x:x+w] = bytes([1])*w
        for target, tile in zip(output, patches):
            target.paste(tile, (x, y))
        placement[key] = slot
    for face, key, local in uses:
        x, y = placement[key]
        face["uv"] = [local[0]+x, local[1]+y, local[2]+x, local[3]+y]
        face["texture"] = 0
    result["resolution"] = {"width": size, "height": size}
    tex.update(width=size, height=size, uv_width=size, uv_height=size, path="", relative_path="",
               internal=True, mode="bitmap", source=png_source(output[0]))
    for layer, im in zip(tex.get("layers", []), output[1:]):
        layer.update(width=size, height=size, data_url=png_source(im))
    check(result, size)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("pack", "check-size"))
    parser.add_argument("model", type=Path)
    parser.add_argument("--size", type=int, default=32)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not 1 <= args.size <= 8192:
        parser.error("size must be 1..8192")
    model = read(args.model)
    if args.mode == "pack":
        if not args.out:
            parser.error("pack needs --out")
        model = pack(model, args.size)
        write_new(args.out, model)
    print(json.dumps(check(model, args.size)))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, TypeError) as exc:
        raise SystemExit(str(exc))
