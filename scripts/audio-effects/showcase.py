#!/usr/bin/env python3
"""Build the audio-effects showcase on one deployment.

1. Speaks every source in showcase.json (Dia, Magpie, Piper norsk/日本語,
   Kokoro, and one ACE-Step song) into the public "Audio effect samples"
   collection. The effects page offers these as its sample voices.
2. Runs every preset over every source with POST /v1/audio/effects and files
   the results into one collection per source ("Audio effects · <title>"),
   in the library's category order, so each collection plays as a tour.

Resumable: what was made is recorded in .captures/audio-effects/<instance>.json
and skipped on the next run. Deployments come from the ic.py saved instances.

    scripts/audio-effects/showcase.py --instance local
    scripts/audio-effects/showcase.py --instance homelab --only magpie-aria-calm
    scripts/audio-effects/showcase.py --instance production --presets telephone,robot
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
IC = os.path.join(ROOT, "integrations", "skills", "inference-club", "scripts", "ic.py")
INSTANCES = os.path.expanduser("~/.config/inference-club/instances.json")


def say(*a):
    print(*a, file=sys.stderr, flush=True)


class Club:
    def __init__(self, name):
        inst = json.load(open(INSTANCES))["instances"].get(name)
        if not inst:
            sys.exit(f"No saved instance '{name}'. Add it with ic.py instance add.")
        self.name = name
        self.base, self.key = inst["base_url"].rstrip("/"), inst["api_key"]

    def call(self, method, path, body=None, timeout=300):
        req = urllib.request.Request(self.base + path, method=method)
        req.add_header("Authorization", f"Bearer {self.key}")
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        for attempt in range(6):
            try:
                with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
                    blob = r.read()
                    return json.loads(blob) if blob else {}
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 5:
                    wait = int(e.headers.get("Retry-After") or 5)
                    say(f"  rate limited, waiting {wait}s")
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"{method} {path} -> {e.code}: {e.read()[:300]!r}") from None


def speak(club, src, collection, visibility):
    """Make one source with ic.py (it knows Dia vs plain TTS, and waits out
    queued music jobs). Returns the request id."""
    cmd = [sys.executable, IC, "-I", club.name]
    if src.get("kind") == "music":
        cmd += ["music", src["text"], "-m", src["model"], "--duration", str(src.get("duration", 30))]
    else:
        cmd += ["speech", src["text"], "-m", src["model"]]
        if src.get("voice"):
            cmd += ["--voice", src["voice"]]
        if src.get("language"):
            cmd += ["--set", f"language={src['language']}"]
    for k, v in (src.get("set") or {}).items():
        cmd += ["--set", f"{k}={v}"]
    cmd += ["--visibility", visibility, "--collection", collection]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    try:
        res = json.loads(out.stdout)
    except ValueError:
        raise RuntimeError(f"ic.py said: {out.stdout[-300:]} {out.stderr[-300:]}")
    if not res.get("ok"):
        raise RuntimeError(f"ic.py failed: {res}")
    return str(res["request_id"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--instance", default="local")
    ap.add_argument("--only", help="comma-separated source keys")
    ap.add_argument("--presets", help="comma-separated preset slugs (default: all)")
    ap.add_argument("--sources-only", action="store_true", help="make the samples, no effects")
    args = ap.parse_args()

    manifest = json.load(open(os.path.join(HERE, "showcase.json")))
    club = Club(args.instance)
    state_dir = os.path.join(ROOT, ".captures", "audio-effects")
    os.makedirs(state_dir, exist_ok=True)
    state_path = os.path.join(state_dir, f"{args.instance}.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {"sources": {}, "effects": {}}

    def save_state():
        json.dump(state, open(state_path, "w"), indent=1, ensure_ascii=False)

    catalog = club.call("GET", "/v1/audio/effects")
    order = [c["key"] for c in catalog["categories"]]
    presets = sorted(catalog["presets"], key=lambda p: order.index(p["category"]))
    if args.presets:
        wanted = set(args.presets.split(","))
        presets = [p for p in presets if p["slug"] in wanted]
    only = set(args.only.split(",")) if args.only else None
    vis = manifest["visibility"]

    for src in manifest["sources"]:
        if only and src["key"] not in only:
            continue
        rid = state["sources"].get(src["key"])
        if not rid:
            say(f"speaking {src['key']} on {src['model']}…")
            rid = speak(club, src, manifest["samples_collection"], vis)
            club.call("PATCH", f"/api/inference/requests/{rid}/", {"title": src["title"]})
            state["sources"][src["key"]] = rid
            save_state()
        say(f"source {src['key']} = request {rid}")
        if args.sources_only:
            continue
        coll = f"{manifest['collection_prefix']} · {src['title']}"[:120]
        done = state["effects"].setdefault(src["key"], {})
        for p in presets:
            if p["slug"] in done:
                continue
            t0 = time.monotonic()
            r = club.call("POST", "/v1/audio/effects", {
                "source": rid, "preset": p["slug"], "title": f"{p['name']} · {src['title']}"[:160],
                "visibility": vis, "collection": coll, "delivery": "url",
            })
            done[p["slug"]] = r.get("public_id") or r.get("id")
            save_state()
            say(f"  {p['slug']:16} {int((time.monotonic() - t0) * 1000):5} ms  → {done[p['slug']]}")
    print(json.dumps({"ok": True, "instance": args.instance, "state": state_path,
                      "sources": state["sources"]}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
