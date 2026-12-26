#!/usr/bin/env python3
"""Talking Machines: your computers gossip about each other, in a short film.

Every machine does its share of the work:

  1. read what each machine runs and how full it is (live)
  2. the chat model writes a short scene from those facts
  3. the image model draws each machine as a character
  4. the voice models speak the lines, a different voice per machine
  5. the video model makes each picture say its line
  6. the clips are joined into one film with subtitles

    scripts/farm/talking_machines.py --instance homelab
    scripts/farm/talking_machines.py -I homelab --topic "who used all the memory?"
    scripts/farm/talking_machines.py -I homelab --setup fleet-setup.json
    scripts/farm/talking_machines.py -I homelab --folder out/machines-1226   # carry on

Every step is saved in the folder, so a stopped or failed run carries on where
it was. Delete a file to make that piece again. Everything made is PRIVATE and
filed in one collection. Needs ffmpeg. Standard library only.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "batch"))
from run import Club, say  # noqa: E402

SIZE = (1024, 576)
LOOK = ("3D animated film still, one cute {body} as a character with big expressive eyes and a "
        "wide friendly mouth on its front panel, {trait}, facing the camera, head and shoulders "
        "framing, cosy home office at night, warm lamp light, shallow depth of field, no text, no letters")


def facts(club):
    """[{name, on, gpu, total, free, runs}] from the machine map, or the catalog."""
    try:
        rows = club.call("GET", "/api/inference/fleet/").get("machines") or []
    except RuntimeError:
        rows = []
    if rows:
        return [{
            "name": m["appearance"].get("label") or m["id"], "on": m["online"],
            "gpu": (m["gpu"] or {}).get("model") or "no GPU", "gb": m["memory"]["total_gb"],
            "free_gb": m["memory"]["free_gb"],
            "runs": [s["models"][0]["name"] if s["models"] else s["name"]
                     for s in m["services"] if s["state"] == "running"],
            "parked": [s["name"] for s in m["services"] if s["state"] == "parked"],
        } for m in rows]
    cat = club.call("GET", "/v1/catalog")
    return [{
        "name": n["name"], "on": n["online"],
        "gpu": ", ".join(g["name"].replace("-", " ") for g in n["gpus"]) or "no GPU",
        "gb": round(sum(g["memory_gb"] for g in n["gpus"])) or None,
        "runs": [m["name"] for s in cat["services"] if s["node"] == n["name"] and s["ready"] for m in s["models"]],
    } for n in cat["nodes"] if not n["name"].startswith("external")]


BODIES = {
    "tower": "tall desktop tower PC", "slab": "small flat square metal mini computer", "laptop": "open laptop",
    "mini": "tiny mini PC", "rack": "rack server"}


def shade(color):
    """A colour word for "#rrggbb"."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    if max(r, g, b) - min(r, g, b) < 24:
        return "white" if r > 200 else "black" if r < 60 else "silver grey"
    return "gold" if r >= g > b else "red" if r > max(g, b) else "green" if g > b else "blue"


def body(look):
    """Words for a machine dressed on the map (a setup file saved from the site)."""
    side = {"open": ", no side panel, its colourful cables and graphics card showing",
            "glass": ", glass side panel with glowing fans inside"} if look.get("model") == "tower" else {}
    return (f"{shade(look['color'])} " if look.get("color") else "") + BODIES.get(look.get("model"), "computer") \
        + side.get(look.get("panel"), "")


def pick(models, kind):
    ids = [m["id"] for m in models if m.get("service_type") == kind]
    if not ids:
        sys.exit(f"No {kind} model is online.")
    return ids


def write_script(club, model, machines, topic, lines):
    ask = f"""These are real computers in one person's home. "on": false means it is switched off.
{json.dumps(machines, indent=1)}

Write a scene of exactly {lines} lines in which these computers gossip{f', about: {topic}' if topic else ''}. Think of an office sitcom: petty, warm, a little jealous.
Rules:
- Three or four different machines speak. A machine that is switched off is talked about behind its back and does not speak.
- When a machine says "I" or "my", it may only mention what is in its OWN entry. When it teases another machine, it says that machine's name and uses a fact from THAT machine's entry.
- Each line answers the one before it. The last line is the punchline.
- Each line is one sentence of 9 to 16 plain spoken words. Write numbers as words. Say model names the way a person would ("Mistral", "Flux"). No stage directions, no emoji.
Reply with JSON only:
{{"title": "...", "cast": [{{"name": "machine name exactly as above", "body": "what it physically looks like, e.g. black desktop tower PC", "trait": "one visible personality trait"}}],
 "lines": [{{"who": "machine name", "say": "..."}}]}}"""
    chat = [{"role": "user", "content": ask}]
    best = None
    for turn in range(5):
        # Thinking stays off: the second look below does the same job in seconds.
        r = club.call("POST", "/v1/chat/completions", {
            "model": model, "messages": chat, "temperature": 0.8, "max_tokens": 1800,
            "chat_template_kwargs": {"enable_thinking": False}})
        text = r["choices"][0]["message"].get("content") or ""
        found = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", text, flags=re.S), re.S)
        try:
            s = json.loads(found.group(0))
            cast = {c["name"] for c in s["cast"]}
            ok = len(s["lines"]) == lines and all(x["who"] in cast and x["say"].strip() for x in s["lines"])
        except (AttributeError, ValueError, KeyError, TypeError):
            ok = False
        if ok and best:
            return s
        if ok:
            best = s
            chat += [{"role": "assistant", "content": text}, {"role": "user", "content":
                "Now be the harsh editor. Check each line against the facts: does the speaker claim something that "
                "belongs to another machine? Is it addressed to the right one? Is it actually funny, and does it answer "
                "the line before? Rewrite every weak line and make the last one land. Same JSON, nothing else."}]
        else:
            say("  the script came back malformed, asking again")
    if best:
        return best
    sys.exit("The chat model did not return a usable script.")


def voices_for(club, tts, cast):
    """A different (model, voice) for each character, spread over the voice models."""
    pools = []
    for m in tts:
        try:
            v = club.call("GET", f"/v1/audio/voices?model={m}", timeout=8, tries=1).get("voices") or []
        except RuntimeError:
            continue
        v = [x if isinstance(x, str) else x.get("id") or x.get("name") for x in v]
        english = [x for x in v if x and re.search(r"EN-US\.\w+$|^en[_-]|^a[fm]_", x)]
        if english:
            pools.append((m, english))
    if not pools:
        sys.exit("No voice model with English voices is online.")
    # The largest pool first: it is the one with room for several characters.
    pools.sort(key=lambda p: -len(p[1]))
    used, out = {}, {}
    for i, c in enumerate(cast):
        m, v = pools[0] if i < 3 else pools[i % len(pools)]
        n = used[m] = used.get(m, -1) + 1
        out[c["name"]] = {"model": m, "voice": v[n % len(v)]}
    return out


def wait_job(club, job, what):
    start = time.time()
    while True:
        j = club.call("GET", f"/v1/jobs/{job}")
        if j.get("status") == "PROCESSED":
            say(f"  {what}: {time.time() - start:.0f}s")
            return j
        if j.get("status") in ("FAILED", "CANCELED"):
            raise RuntimeError(f"{what} failed: {str(j.get('error'))[:200]}")
        time.sleep(4)


def queue(club, path, body, args):
    r = club.call("POST", path, {**body, "async": True, "delivery": "url",
                                 "visibility": "PRIVATE", "collection": args.collection})
    return r.get("job_id") or r.get("id") or r.get("request_id")


def data_uri(path, mime):
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def seconds(path):
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]))


def join(clips, lines, out):
    """One film. Subtitles are a soft track, so no font or text filter is needed."""
    srt, t = [], 0.0

    def stamp(x):
        ms = round(x * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    for i, (clip, line) in enumerate(zip(clips, lines), 1):
        d = seconds(clip)
        srt.append(f"{i}\n{stamp(t)} --> {stamp(t + d - 0.05)}\n{line['who']}: {line['say']}\n")
        t += d
    subs = out.with_suffix(".srt")
    subs.write_text("\n".join(srt))
    w, h = SIZE
    parts = "".join(
        f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=24,setsar=1[v{i}];"
        f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,loudnorm=I=-16:TP=-1.5[a{i}];"
        for i in range(len(clips)))
    chain = "".join(f"[v{i}][a{i}]" for i in range(len(clips)))
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *sum((["-i", str(c)] for c in clips), []), "-i", str(subs),
         "-filter_complex", f"{parts}{chain}concat=n={len(clips)}:v=1:a=1[v][a]",
         "-map", "[v]", "-map", "[a]", "-map", f"{len(clips)}:s", "-c:v", "libx264", "-crf", "19",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-c:s", "mov_text",
         "-movflags", "+faststart", str(out)], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-I", "--instance", required=True)
    ap.add_argument("--topic", default="")
    ap.add_argument("--lines", type=int, default=6)
    ap.add_argument("--folder", type=Path)
    ap.add_argument("--setup", type=Path, help="setup file saved from the map, so the cast looks like your machines")
    ap.add_argument("--collection", default="Talking Machines")
    args = ap.parse_args()
    out = args.folder or Path("out") / f"machines-{time.strftime('%m%d-%H%M')}"
    out.mkdir(parents=True, exist_ok=True)
    club = Club(args.instance)
    models = club.call("GET", "/v1/models")["data"]
    began = time.time()

    plan = out / "script.json"
    if not plan.exists():
        machines = facts(club)
        say(f"1. {len(machines)} machines. Writing the scene.")
        s = write_script(club, pick(models, "llm")[0], machines, args.topic, args.lines)
        looks = json.loads(args.setup.read_text())["machines"] if args.setup else {}
        for c in s["cast"]:
            if looks.get(c["name"], {}).get("model"):
                c["body"] = body(looks[c["name"]])
        s["voices"] = voices_for(club, pick(models, "tts"), s["cast"])
        plan.write_text(json.dumps(s, indent=1))
    s = json.loads(plan.read_text())
    say(f"\n   {s['title']}\n" + "\n".join(f"   {x['who']}: {x['say']}" for x in s["lines"]) + "\n")

    say("2. Drawing the cast and recording the lines.")
    todo = []
    for c in s["cast"]:
        f = out / f"face-{c['name']}.png"
        if not f.exists():
            todo.append((c, f, queue(club, "/v1/images/generations", {
                "model": pick(models, "image")[0], "prompt": LOOK.format(**c),
                "size": f"{SIZE[0]}x{SIZE[1]}"}, args)))
    for i, line in enumerate(s["lines"]):
        f = out / f"line-{i}.wav"
        if not f.exists():
            f.write_bytes(club.call("POST", "/v1/audio/speech", {
                **s["voices"][line["who"]], "input": line["say"], "response_format": "wav",
                "visibility": "PRIVATE"}, raw=True))
    for c, f, job in todo:
        j = wait_job(club, job, f"face of {c['name']}")
        f.write_bytes(club.call("GET", j["image_urls"][0], raw=True))
        club.call("PATCH", f"/api/inference/requests/{j['id']}/title/", {"title": f"{c['name']}, as a character"})

    say("3. Making them talk.")
    traits, jobs = {c["name"]: c for c in s["cast"]}, []
    for i, line in enumerate(s["lines"]):
        clip = out / f"clip-{i}.mp4"
        if clip.exists():
            continue
        voice, c = out / f"line-{i}.wav", traits[line["who"]]
        jobs.append((i, line, clip, queue(club, "/v1/videos/generations", {
            "model": pick(models, "video")[0], "image": data_uri(out / f"face-{line['who']}.png", "image/png"),
            "audio": data_uri(voice, "audio/wav"), "duration": max(2, round(seconds(voice) + 0.5)),
            "width": SIZE[0], "height": SIZE[1],
            "prompt": f"The {c['body']} character talks to the camera, its mouth moving with every word, "
                      f"blinking and gesturing, {c['trait']}. It says: \"{line['say']}\" Static camera."}, args)))
    for i, line, clip, job in jobs:
        j = wait_job(club, job, f"clip {i + 1} of {len(s['lines'])}")
        clip.write_bytes(club.call("GET", j["video_url"], raw=True))
        club.call("PATCH", f"/api/inference/requests/{j['id']}/title/", {"title": f"{line['who']}: {line['say']}"[:120]})

    film = out / "film.mp4"
    join([out / f"clip-{i}.mp4" for i in range(len(s["lines"]))], s["lines"], film)
    say(f"\nDone in {(time.time() - began) / 60:.1f} min: {film} ({seconds(film):.0f}s)")
    print(json.dumps({"ok": True, "title": s["title"], "film": str(film), "collection": args.collection}))


if __name__ == "__main__":
    main()
