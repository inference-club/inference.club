#!/usr/bin/env python3
"""Make the small real assets the homepage scenes draw.

    scripts/showcase/scene_assets.py --instance local --mesh grumpy-cat=670
    scripts/showcase/scene_assets.py --peaks

`--mesh <id>=<request id>` turns a finished 3D request into a light mesh. A
model from the 3D service is about half a million triangles and 17 MB: far
too heavy for a homepage. This merges its vertices on a grid (vertex
clustering) down to a few thousand triangles, gives every vertex the average
colour of the model's own texture around it, and writes
`frontend/public/scenes/models/<id>.mesh` (about 150 KB), a much coarser
`<id>.wire.mesh` for drawing as a wireframe, the picture the
model was made from as `<id>.webp`, and `index.json` describing where each
one came from.

`--peaks` reads the showcase's spoken clip and writes its loudness over time
to `frontend/public/scenes/speech-peaks.json`, so the speech lane can draw
the real voice.

Needs `cwebp`, `dwebp` (or `magick` for PNG/JPEG textures) and `ffmpeg` on
PATH. Standard library only.

Mesh file layout (little endian): "ICMS", uint32 vertices, uint32 triangles,
vertices*3 int16 positions (the model centred and scaled so its longest side
spans -32767..32767, Y up), vertices*3 uint8 sRGB colours, triangles*3 uint16
indices (uint32 when there are more than 65535 vertices).
"""

import argparse
import array
import json
import os
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate import ROOT, Club, say  # noqa: E402

OUT = os.path.join(ROOT, "frontend", "public", "scenes", "models")
FLOAT, UINT32, UINT16 = 5126, 5125, 5123


def read_glb(blob):
    magic, _, _ = struct.unpack_from("<4sII", blob, 0)
    if magic != b"glTF":
        raise ValueError("not a GLB file")
    n, _ = struct.unpack_from("<II", blob, 12)
    doc = json.loads(blob[20:20 + n])
    m, _ = struct.unpack_from("<II", blob, 20 + n)
    return doc, memoryview(blob)[28 + n:28 + n + m]


def accessor(doc, binary, index):
    acc = doc["accessors"][index]
    view = doc["bufferViews"][acc["bufferView"]]
    if view.get("byteStride"):
        raise ValueError("interleaved buffers are not handled")
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[acc["type"]]
    code = {FLOAT: "f", UINT32: "I", UINT16: "H"}[acc["componentType"]]
    out = array.array(code)
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    out.frombytes(binary[start:start + acc["count"] * width * out.itemsize])
    return out


def texture(doc, binary):
    """The base-colour texture as (width, height, RGB bytes), or None."""
    try:
        mat = doc["materials"][doc["meshes"][0]["primitives"][0]["material"]]
        tex = doc["textures"][mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
        src = (tex.get("extensions", {}).get("EXT_texture_webp") or tex)["source"]
        image = doc["images"][src]
        view = doc["bufferViews"][image["bufferView"]]
    except (KeyError, IndexError):
        return None
    start = view.get("byteOffset", 0)
    with tempfile.TemporaryDirectory() as tmp:
        raw, ppm = os.path.join(tmp, "t.img"), os.path.join(tmp, "t.ppm")
        open(raw, "wb").write(binary[start:start + view["byteLength"]])
        cmd = ["dwebp", "-quiet", raw, "-ppm", "-o", ppm] if image.get("mimeType") == "image/webp" \
            else ["magick", raw, "-depth", "8", ppm]
        subprocess.run(cmd, check=True, capture_output=True)
        data = open(ppm, "rb").read()
    # P6\n<w> <h>\n255\n<bytes>
    parts = data.split(b"\n", 3)
    w, h = (int(x) for x in parts[1].split())
    return w, h, parts[3]


def simplify(blob, grid=64):
    """Vertex clustering: one vertex per occupied grid cell."""
    doc, binary = read_glb(blob)
    prim = doc["meshes"][0]["primitives"][0]
    pos = accessor(doc, binary, prim["attributes"]["POSITION"])
    uv = accessor(doc, binary, prim["attributes"]["TEXCOORD_0"]) if "TEXCOORD_0" in prim["attributes"] else None
    idx = accessor(doc, binary, prim["indices"])
    tex = texture(doc, binary) if uv else None
    count = len(pos) // 3

    lo = [min(pos[k::3]) for k in range(3)]
    hi = [max(pos[k::3]) for k in range(3)]
    mid = [(lo[k] + hi[k]) / 2 for k in range(3)]
    span = max(hi[k] - lo[k] for k in range(3))
    cell = span / grid

    cluster_of, sums, cells = array.array("I", bytes(4 * count)), [], {}
    for v in range(count):
        x, y, z = pos[v * 3], pos[v * 3 + 1], pos[v * 3 + 2]
        key = (int((x - lo[0]) / cell), int((y - lo[1]) / cell), int((z - lo[2]) / cell))
        c = cells.get(key)
        if c is None:
            c = cells[key] = len(sums)
            sums.append([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0])
        cluster_of[v] = c
        acc = sums[c]
        acc[0] += x; acc[1] += y; acc[2] += z; acc[6] += 1
        if tex:
            w, h, pixels = tex
            px = min(w - 1, max(0, int(uv[v * 2] % 1 * w)))
            py = min(h - 1, max(0, int(uv[v * 2 + 1] % 1 * h)))
            o = (py * w + px) * 3
            acc[3] += pixels[o]; acc[4] += pixels[o + 1]; acc[5] += pixels[o + 2]
        else:
            acc[3] += 200; acc[4] += 200; acc[5] += 200

    xyz, rgb = array.array("h"), bytearray()
    for acc in sums:
        n = acc[6]
        for k in range(3):
            xyz.append(max(-32767, min(32767, round((acc[k] / n - mid[k]) * 2 / span * 32767))))
        rgb += bytes(min(255, round(acc[3 + k] / n)) for k in range(3))

    seen, tris = set(), array.array("H" if len(sums) <= 65535 else "I")
    for f in range(len(idx) // 3):
        a, b, c = cluster_of[idx[f * 3]], cluster_of[idx[f * 3 + 1]], cluster_of[idx[f * 3 + 2]]
        if a == b or b == c or a == c:
            continue
        key = tuple(sorted((a, b, c)))
        if key in seen:
            continue
        seen.add(key)
        tris.extend((a, b, c))
    if sys.byteorder != "little":
        xyz.byteswap(); tris.byteswap()
    data = b"ICMS" + struct.pack("<II", len(sums), len(tris) // 3) + xyz.tobytes() + bytes(rgb) + tris.tobytes()
    return data, len(idx) // 3, len(sums), len(tris) // 3


def peaks(path, count=240):
    """Loudness of an audio file over time, as `count` values in 0..1."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         check=True, capture_output=True).stdout
    samples = array.array("h")
    samples.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    step = max(1, len(samples) // count)
    out = [max(abs(x) for x in samples[i * step:(i + 1) * step] or [0]) for i in range(count)]
    top = max(out) or 1
    return [round(v / top, 3) for v in out]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--instance", "-I", help="Saved deployment the 3D requests live on (needed for --mesh).")
    ap.add_argument("--mesh", action="append", default=[], metavar="ID=REQUEST", help="A finished 3D request to turn into a mesh.")
    ap.add_argument("--grid", type=int, default=38, help="Grid cells along the model's longest side.")
    ap.add_argument("--wire-grid", type=int, default=12, help="A coarser grid for the copy drawn as a wireframe.")
    ap.add_argument("--peaks", action="store_true", help="Write the spoken clip's waveform.")
    a = ap.parse_args()

    if a.peaks:
        scenes = os.path.dirname(OUT)
        os.makedirs(scenes, exist_ok=True)
        clip = os.path.join(ROOT, "frontend", "public", "showcase", "speech-welcome.mp3")
        values = peaks(clip)
        json.dump({"source": "showcase/speech-welcome.mp3", "peaks": values}, open(os.path.join(scenes, "speech-peaks.json"), "w"))
        say(f"  made  speech-peaks.json: {len(values)} values")

    if not a.mesh:
        return
    if not a.instance:
        sys.exit("--mesh needs --instance")
    club = Club(a.instance)
    os.makedirs(OUT, exist_ok=True)
    index_path = os.path.join(OUT, "index.json")
    index = json.load(open(index_path)) if os.path.exists(index_path) else {"models": []}
    by_id = {m["id"]: m for m in index["models"]}
    for spec in a.mesh:
        name, rid = spec.split("=")
        d = club.call("GET", f"/api/inference/requests/{rid}/")
        if not d.get("model_url"):
            say(f"  FAIL  {name}: request {rid} has no model")
            continue
        blob = club.call("GET", d["model_url"], raw=True)
        data, faces, vertices, triangles = simplify(blob, a.grid)
        open(os.path.join(OUT, f"{name}.mesh"), "wb").write(data)
        # A much coarser copy: a wireframe of the full mesh is too dense to read.
        open(os.path.join(OUT, f"{name}.wire.mesh"), "wb").write(simplify(blob, a.wire_grid)[0])
        # The picture the model was made from, for scenes that show both.
        image = None
        if d.get("input_image_url"):
            raw = os.path.join(OUT, f"{name}.src")
            open(raw, "wb").write(club.call("GET", d["input_image_url"], raw=True))
            subprocess.run(["cwebp", "-quiet", "-q", "80", "-resize", "480", "0", raw, "-o",
                            os.path.join(OUT, f"{name}.webp")], check=True, capture_output=True)
            os.remove(raw)
            image = f"{name}.webp"
        host = d.get("host") or {}
        gpus = [host["gpu"]] if host.get("gpu") else host.get("gpus") or []
        by_id[name] = {
            "id": name, "src": f"{name}.mesh", "wire": f"{name}.wire.mesh", "image": image, "triangles": faces,
            "shown_vertices": vertices, "shown_triangles": triangles,
            "model": d.get("model_name"), "seed": (d.get("mesh") or {}).get("seed"),
            "gpu": gpus[0].get("model") if gpus else None,
            "seconds": round((d.get("latency_ms") or 0) / 1000, 1) or None,
        }
        say(f"  made  {name} from request {rid}: {faces} triangles -> {triangles} triangles, "
            f"{vertices} vertices, {len(data) // 1024} KB")
    index["models"] = [m for m in by_id.values() if os.path.exists(os.path.join(OUT, m["src"]))]
    json.dump(index, open(index_path, "w"), indent=1)
    open(index_path, "a").write("\n")


if __name__ == "__main__":
    main()
