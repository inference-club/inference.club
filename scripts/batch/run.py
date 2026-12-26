#!/usr/bin/env python3
"""Run a big batch of generations against an inference.club deployment,
safely and in the right order.

A batch is a JSON manifest (see first-night.json): image collections, edit
chains, albums of songs with cover art, and articles to narrate. This script
sends it to one deployment through the club's own queue and keeps a state
file, so it can be stopped and started as often as you like: nothing is sent
twice, and it picks up where it left off.

    scripts/batch/run.py plan    first-night --instance homelab   # counts, checks, time; sends nothing
    scripts/batch/run.py run     first-night --instance homelab   # everything, until done
    scripts/batch/run.py run     first-night -I homelab --only images
    scripts/batch/run.py run     first-night -I homelab --only "Tiny Workers,Night Drive"
    scripts/batch/run.py status  first-night -I homelab

What `run` does, repeatedly, until nothing is left:

  1. submits images, covers and songs as queued jobs (a few dozen outstanding
     at a time), each filed in its collection, each with an idempotency key
  2. as jobs finish: titles them, attaches each cover to its song
  3. once a picture an edit depends on exists, runs the edit
  4. narrates the articles one at a time (they share one voice model)

`--only` takes kinds (images, edits, music, narrations), collection or album
names, or item ids, comma-separated. `--sample` keeps only entries marked
`"sample": true`; `--limit N` keeps the first N songs after the other filters.
An album's own `cover` prompt becomes its collection's cover. A song's `bpm`
and `tags` ride along in the music request.

Deployments are the CLI's saved instances (ic.py instance add ...). State is
kept in ~/.config/inference-club/batches/. Standard library only.
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.expanduser("~/.config/inference-club")
WINDOW = 24  # queued jobs outstanding at once
PAUSE = 1.2  # seconds between calls (the API allows 60 a minute)
SECONDS = {"image": 12, "edit": 20, "cover": 12, "song": 25}  # rough, for the plan
WORDS_PER_PIECE, SECONDS_PER_PIECE = 32, 32


def say(*a):
    print(*a, file=sys.stderr, flush=True)


class Club:
    def __init__(self, name):
        cfg = json.load(open(os.path.join(CONFIG, "instances.json")))
        inst = cfg["instances"].get(name)
        if not inst:
            sys.exit(f"No saved instance '{name}'. Add it with ic.py instance add.")
        self.base, self.key = inst["base_url"].rstrip("/"), inst["api_key"]

    def call(self, method, path, body=None, *, headers=None, data=None, raw=False, timeout=600, tries=8):
        url = path if path.startswith("http") else self.base + path
        for attempt in range(tries):
            req = urllib.request.Request(url, method=method)
            if url.startswith(self.base):  # the key never leaves the deployment
                req.add_header("Authorization", f"Bearer {self.key}")
            payload = data
            if body is not None:
                payload = json.dumps(body).encode()
                req.add_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, data=payload, timeout=timeout) as r:
                    blob = r.read()
                time.sleep(PAUSE)
                return blob if raw else (json.loads(blob) if blob else {})
            except urllib.error.HTTPError as e:
                detail = e.read()[:300]
                if e.code == 429 and attempt < tries - 1:  # rate limit or a busy GPU: wait as told
                    wait = min(120, int(e.headers.get("Retry-After") or 15))
                    say(f"    busy, waiting {wait}s")
                    time.sleep(wait)
                    continue
                if e.code in (502, 503, 504) and attempt < min(5, tries - 1):  # the server is restarting
                    time.sleep(15)
                    continue
                raise RuntimeError(f"{method} {path} -> {e.code}: {detail!r}") from None
            except OSError as e:  # URLError, timeouts, and resets while the server restarts
                if attempt < min(3, tries - 1):
                    time.sleep(10)
                    continue
                raise RuntimeError(f"{method} {path} -> {e}") from None
        raise RuntimeError(f"{method} {path} -> still busy after retries")


def load_manifest(name):
    path = name if os.path.exists(name) else os.path.join(HERE, f"{name}.json")
    return json.load(open(path))


def slug_id(s):
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")


VIDEO_WINDOW = 4  # videos waiting at once; each is about a minute on one card


def flatten(m):
    """Every piece of work in the manifest, in the order it should happen."""
    out = []
    for col in m.get("collections", []):
        for i in col["images"]:
            out.append({**i, "kind": "image", "group": col["name"], "about": col.get("description", "")})
    for alb in m.get("albums", []):
        if alb.get("cover"):  # the album's own picture, set as its collection's cover
            out.append({"id": f"album-{alb.get('slug') or slug_id(alb['name'])}-cover", "kind": "cover",
                        "group": alb["name"], "album_cover": True, "title": f"{alb['name']} (album cover)",
                        "prompt": alb["cover"], "size": "1024x1024",
                        "sample": any(s.get("sample") for s in alb["songs"])})
        for s in alb["songs"]:
            out.append({"id": f"{s['id']}-cover", "kind": "cover", "group": alb["name"],
                        "title": f"{s['title']} (cover)", "prompt": s["cover"], "size": "1024x1024",
                        **({"sample": s["sample"]} if "sample" in s else {})})
            out.append({**s, "kind": "song", "group": alb["name"], "about": alb.get("description", "")})
    eds = m.get("edits") or {}
    for e in eds.get("items", []):
        out.append({**e, "kind": "edit", "group": eds.get("collection", "Remixes"), "about": eds.get("description", "")})
    clips = m.get("clips") or {}
    for c in clips.get("items", []):
        group, about = clips.get("collection", "Moving Pictures"), clips.get("description", "")
        out.append({"id": c["id"], "kind": "image", "group": group, "about": about, "title": c["title"],
                    "prompt": c["image"], "size": c.get("size", "1344x768")})
        out.append({"id": f"{c['id']}-video", "kind": "video", "group": group, "about": about, "source": c["id"],
                    "title": f"{c['title']} (moving)", "prompt": c["motion"], "duration": c.get("duration", 5),
                    "width": c.get("width", 1024), "height": c.get("height", 576)})
    # Series of short stories: each story is a few shots of one character. The
    # first shot is drawn; later shots are edits of it, so they stay consistent.
    # Each shot becomes a video, and each story gets an instrumental score.
    for ser in m.get("series", []):
        group, about = ser["collection"], ser.get("description", "")
        for st in ser["stories"]:
            first = f"{st['id']}-1"
            for k, shot in enumerate(st["shots"], 1):
                sid = f"{st['id']}-{k}"
                base = {"id": sid, "group": group, "about": about, "title": f"{st['title']} · {k}",
                        "series": group, "story": st["title"], "shot": k}
                if k > 1 and (shot.get("edit") or not ser.get("fresh")):
                    out.append({**base, "kind": "edit", "source": first,
                                "prompt": f"{shot.get('edit') or shot['image']}. Keep the same character design, materials, art style and lighting."})
                else:  # the first shot, and every shot of a series marked "fresh"
                    out.append({**base, "kind": "image", "prompt": f"{ser['style']}. {shot['image']}", "size": "1344x768"})
                out.append({**base, "id": f"{sid}-video", "kind": "video", "source": sid, "prompt": shot["motion"],
                            "duration": shot.get("duration", 5), "width": 1024, "height": 576})
            if ser.get("music"):
                out.append({"file": slug_id(st["title"]), "id": f"{st['id']}-score", "kind": "song", "group": m.get("scores_album", "Scores"),
                            "about": "Instrumental scores for the short films.", "title": f"{st['title']} (score)",
                            "prompt": f"{ser['music']}, {st.get('mood', 'gentle')}, instrumental, no vocals",
                            "duration": m.get("score_seconds", 30), "cover_of": first,
                            "series": group, "story": st["title"]})
        # Longer songs laid under the whole series reel, one after another.
        for n, prompt in enumerate(ser.get("songs", []), 1):
            out.append({"id": f"{ser['id']}-song-{n}", "file": f"{ser['id']}-song-{n}", "kind": "song",
                        "group": m.get("scores_album", "Scores"), "about": "Music for the short films.",
                        "title": f"{group} · song {n}", "prompt": prompt, "duration": m.get("song_seconds", 75),
                        "cover_of": f"{ser['stories'][(n - 1) % len(ser['stories'])]['id']}-1",
                        "series": group, "series_song": n})
    for n in (m.get("narrations") or {}).get("items", []):
        out.append({**n, "kind": "narration", "group": "narrations"})
    return out


KIND_WORDS = {"images": {"image"}, "edits": {"edit"}, "music": {"song", "cover"}, "narrations": {"narration"},
              "videos": {"video"}}


def with_needs(keep, items):
    """A song needs its cover, and an edit or video its source picture."""
    ids = {i["id"] for i in keep}
    for i in list(keep):
        if i["kind"] == "song":
            need = i.get("cover_of") or f"{i['id']}-cover"
        else:
            need = i.get("source") if i["kind"] in ("edit", "video") else None
        if need and need not in ids:
            dep = next((x for x in items if x["id"] == need), None)
            if dep is not None:
                keep.insert(0, dep)
                ids.add(need)
    return keep


def wanted(items, only):
    if not only:
        return items
    picks = {s.strip().lower() for s in only.split(",") if s.strip()}
    kinds = set().union(*(KIND_WORDS[p] for p in picks if p in KIND_WORDS)) if picks & KIND_WORDS.keys() else set()
    keep = [i for i in items if i["kind"] in kinds or i["group"].lower() in picks or i["id"].lower() in picks]
    return with_needs(keep, items)


def sampled(items):
    """`--sample`: only entries marked `"sample": true` (and what they need)."""
    return with_needs([i for i in items if i.get("sample") is True], items)


def limited(items, n):
    """`--limit N`: the first N songs (in manifest order) and what they need;
    album covers only for albums that still have a song. Other kinds are kept."""
    all_songs = [i["id"] for i in items if i["kind"] == "song"]
    keep_songs = set(all_songs[:n])
    song_covers = {f"{s}-cover" for s in all_songs}
    groups = {i["group"] for i in items if i["id"] in keep_songs}
    out = []
    for i in items:
        if i["kind"] == "song":
            ok = i["id"] in keep_songs
        elif i.get("album_cover"):
            ok = i["group"] in groups
        elif i["id"] in song_covers:  # a song's own cover goes with its song
            ok = i["id"][: -len("-cover")] in keep_songs
        else:
            ok = True
        if ok:
            out.append(i)
    return with_needs(out, items)


class State:
    def __init__(self, instance, name):
        os.makedirs(os.path.join(CONFIG, "batches"), exist_ok=True)
        self.path = os.path.join(CONFIG, "batches", f"{instance}-{name}.json")
        self.data = json.load(open(self.path)) if os.path.exists(self.path) else {}

    def get(self, iid):
        return self.data.get(iid) or {}

    def set(self, iid, **fields):
        self.data[iid] = {**self.get(iid), **fields}
        tmp = self.path + ".tmp"
        json.dump(self.data, open(tmp, "w"), indent=1)
        os.replace(tmp, self.path)


def multipart(fields, files):
    """multipart/form-data body. files: {name: (filename, bytes, content_type)}."""
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for k, (fname, blob, ctype) in files.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                     f"Content-Type: {ctype}\r\n\r\n".encode() + blob + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def cmd_plan(m, items, club, state):
    counts = {}
    for i in items:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    words = sum(i.get("words", 0) for i in items if i["kind"] == "narration")
    gpu = sum(SECONDS[k] * n for k, n in counts.items() if k in SECONDS)
    voice = words / WORDS_PER_PIECE * SECONDS_PER_PIECE
    models = {x["id"]: x for x in club.call("GET", "/v1/models").get("data", [])}
    need = {"images, covers and edits": m["image_model"], "songs": m["music_model"]}
    voice_ok = any("voice-cloning" in (x.get("supported_features") or []) for x in models.values())
    left = [i for i in items if state.get(i["id"]).get("status") != "done"]
    print(json.dumps({
        "manifest": m["name"], "deployment": club.base, "visibility": m.get("visibility"),
        "to_make": counts, "already_done_here": len(items) - len(left),
        "groups": sorted({i["group"] for i in items if i["kind"] != "narration"}),
        "models": {job: {"model": mid, "online": mid in models} for job, mid in need.items()}
                  | {"narration voice": {"model": "any voice-cloning model", "online": voice_ok}},
        "rough_time": {"pictures_and_music_minutes": round(gpu / 60), "narration_minutes": round(voice / 60),
                       "narration_words": words,
                       "note": "Pictures and music queue behind whatever else is using those GPUs. "
                               "Narration runs one article at a time on the voice model."},
        "state_file": state.path,
    }, indent=1))


def submit(m, club, state, item):
    """Queue one image, cover or song. Returns the job id."""
    key = f"batch:{m['name']}:{item['id']}:{state.get(item['id']).get('try', 0)}"
    common = {"async": True, "visibility": m.get("visibility", "PRIVATE")}
    if item["kind"] != "cover":  # covers live on their songs, not in a collection of their own
        common["collection"] = item["group"]
    if item["kind"] == "song":
        path, body = "/v1/music/generations", {
            "model": m["music_model"], "prompt": item["prompt"], "lyrics": item.get("lyrics") or "[instrumental]",
            "audio_duration": item["duration"], "title": item["title"], **common}
        if isinstance(item.get("bpm"), int):  # ACE-Step takes a tempo hint
            body["bpm"] = item["bpm"]
        if item.get("tags"):  # facet:value strings; a server that doesn't know them ignores them
            body["tags"] = list(item["tags"])
    else:
        path, body = "/v1/images/generations", {
            "model": m["image_model"], "prompt": item["prompt"], "size": item.get("size", "1024x1024"), **common}
        if "image_upsample" in m:  # false = paint the prompt as written (no LLM rewrite)
            body["upsample"] = bool(m["image_upsample"])
    r = club.call("POST", path, body, headers={"Idempotency-Key": key})
    job = r.get("job_id") or r.get("id") or r.get("request_id")
    if not job:
        raise RuntimeError(f"no job id in {str(r)[:200]}")
    return int(job)


def submit_video(m, club, state, item):
    """Queue a video that starts from a finished picture. Returns the job id."""
    blob = club.call("GET", state.get(item["source"])["url"], raw=True)
    key = f"batch:{m['name']}:{item['id']}:{state.get(item['id']).get('try', 0)}"
    r = club.call("POST", "/v1/videos/generations", {
        "model": m.get("video_model", "ltx-2"), "prompt": item["prompt"],
        "image": "data:image/png;base64," + base64.b64encode(blob).decode(),
        "duration": item["duration"], "width": item["width"], "height": item["height"],
        "async": True, "delivery": "url", "visibility": m.get("visibility", "PRIVATE"), "collection": item["group"],
    }, headers={"Idempotency-Key": key})
    job = r.get("job_id") or r.get("id") or r.get("request_id")
    if not job:
        raise RuntimeError(f"no job id in {str(r)[:200]}")
    return int(job)


def finish(club, state, item, job):
    """A finished job: give it its title; attach a song's cover."""
    rid = job["id"]
    club.call("PATCH", f"/api/inference/requests/{rid}/title/", {"title": item["title"]})
    if item["kind"] == "song":
        cover = state.get(item.get("cover_of") or f"{item['id']}-cover")
        if cover.get("status") == "failed":
            pass  # no cover to attach
        elif cover.get("status") == "done":
            club.call("PATCH", f"/api/inference/requests/{rid}/cover/", {"cover_request_id": cover["request"]})
        else:
            return False  # come back when the cover exists
    state.set(item["id"], status="done", request=rid, url=(job.get("image_urls") or [None])[0] or job.get("video_url"))
    return True


def run_edit(m, club, state, item):
    src = state.get(item["source"])
    blob = club.call("GET", src["url"], raw=True)
    body, ctype = multipart(
        {"model": m["image_model"], "prompt": item["prompt"], "visibility": m.get("visibility", "PRIVATE"),
         "collection": item["group"]},
        {"image": ("source.png", blob, "image/png")})
    r = club.call("POST", "/v1/images/edits", data=body, headers={"Content-Type": ctype})
    rid = int(r["request_id"])
    club.call("PATCH", f"/api/inference/requests/{rid}/title/", {"title": item["title"]})
    state.set(item["id"], status="done", request=rid, url=r["data"][0]["url"])


def list_collections(club):
    """All of the caller's collections. Today the endpoint returns a plain
    list; if it is ever paginated (DRF {"results", "next"}), follow `next`."""
    page, out, seen = club.call("GET", "/api/inference/collections/"), [], set()
    while True:
        if isinstance(page, list):
            return out + page
        out += page.get("results", [])
        nxt = page.get("next")
        if not nxt or nxt in seen:
            return out
        seen.add(nxt)
        # The next link may name the host differently (proxy, http vs https);
        # ask the same deployment for the same path so the key stays put.
        u = urllib.parse.urlsplit(nxt)
        page = club.call("GET", u.path + (f"?{u.query}" if u.query else ""))


def describe_groups(m, club, items):
    """Give each collection its description (collections are created by the
    first request filed into them)."""
    about = {i["group"]: i.get("about") for i in items if i.get("about")}
    for c in list_collections(club):
        if c["name"] in about and not c.get("description"):
            club.call("PATCH", f"/api/inference/collections/{c['slug']}/", {"description": about[c["name"]]})


def attach_album_covers(club, state, items):
    """An album's own cover picture becomes its collection's cover, once the
    picture is done and the collection exists (made by its first song)."""
    todo = [i for i in items if i.get("album_cover") and state.get(i["id"]).get("status") == "done"
            and not state.get(i["id"]).get("attached")
            and any(x["kind"] == "song" and x["group"] == i["group"] and state.get(x["id"]).get("status") == "done"
                    for x in items)]
    if not todo:
        return
    slugs = {c["name"]: c["slug"] for c in list_collections(club)}
    for i in todo:
        slug = slugs.get(i["group"])
        if not slug:
            continue
        try:
            club.call("PATCH", f"/api/inference/collections/{slug}/",
                      {"cover_request_id": state.get(i["id"])["request"], "kind": "album"})
            state.set(i["id"], attached=True)
            say(f"  cover   album {i['group']}")
        except RuntimeError as e:
            say(f"  FAIL    album cover {i['group']}: {str(e)[:160]}")
            state.set(i["id"], attached="failed")


def reuse(m, items, state, instance):
    """`"reuse": "<other batch>"`: take that batch's finished pictures and songs
    instead of making them again, so only the videos differ (same first frames,
    a different video model)."""
    other = State(instance, m["reuse"])
    n = 0
    for i in items:
        if i["kind"] in ("image", "edit", "cover", "song") and not state.get(i["id"]) and other.get(i["id"]).get("status") == "done":
            state.set(i["id"], **other.get(i["id"]), reused=m["reuse"])
            n += 1
    if n:
        say(f"  reused {n} finished pictures and songs from {m['reuse']}")


def cmd_run(m, items, club, state):
    queued_kinds = ("image", "cover", "song")
    described = False
    announced = False
    while True:
        st = lambda i: state.get(i["id"]).get("status")  # noqa: E731
        paused = os.path.exists(state.path + ".paused")
        if paused != announced:
            say("  paused: nothing new is sent; what is already queued still finishes" if paused else "  resumed")
            announced = paused
        # 1) top up the queue
        outstanding = [i for i in items if i["kind"] in queued_kinds + ("video",) and st(i) == "queued"]
        for item in items:
            if paused or len(outstanding) >= WINDOW:
                break
            if item["kind"] in queued_kinds and st(item) in (None, "retry"):
                try:
                    job = submit(m, club, state, item)
                except RuntimeError as e:
                    say(f"  FAIL  submit {item['id']}: {str(e)[:160]}")
                    state.set(item["id"], status="failed", error=str(e)[:200])
                    continue
                state.set(item["id"], status="queued", job=job)
                outstanding.append(item)
                say(f"  queued  {item['kind']:5} {item['id']} (job {job})")
        # videos whose first frame exists
        for item in items:
            if paused or sum(1 for i in outstanding if i["kind"] == "video") >= VIDEO_WINDOW:
                break
            if item["kind"] == "video" and st(item) in (None, "retry") and state.get(item["source"]).get("status") == "done":
                try:
                    job = submit_video(m, club, state, item)
                except RuntimeError as e:
                    say(f"  FAIL  submit {item['id']}: {str(e)[:160]}")
                    state.set(item["id"], status="failed", error=str(e)[:200])
                    continue
                state.set(item["id"], status="queued", job=job)
                outstanding.append(item)
                say(f"  queued  video {item['id']} (job {job})")
        # 2) collect what has finished
        for item in outstanding:
            job = club.call("GET", f"/v1/jobs/{state.get(item['id'])['job']}")
            if job.get("status") == "PROCESSED":
                if finish(club, state, item, job):
                    say(f"  done    {item['kind']:5} {item['id']}: {item['title']}")
            elif job.get("status") in ("FAILED", "CANCELED", "REQUESTED"):
                say(f"  FAIL    {item['kind']:5} {item['id']}: {str(job.get('error'))[:140]}")
                state.set(item["id"], status="failed", error=str(job.get("error"))[:200])
        # songs whose audio finished before their cover
        for item in items:
            if item["kind"] == "song" and st(item) == "queued" and state.get(f"{item['id']}-cover").get("status") == "failed":
                state.set(item["id"], status="done", request=state.get(item["id"])["job"], note="no cover")
        # 3) edits whose source picture exists
        edits_now = 0
        for item in items:
            if paused or edits_now >= 3:  # edits are answered in place; do a few, then go back to collecting
                break
            if item["kind"] == "edit" and st(item) is None and state.get(item["source"]).get("status") == "done":
                edits_now += 1
                try:
                    run_edit(m, club, state, item)
                    say(f"  done    edit  {item['id']}: {item['title']}")
                except RuntimeError as e:
                    say(f"  FAIL    edit  {item['id']}: {str(e)[:160]}")
                    state.set(item["id"], status="failed", error=str(e)[:200])
        if not described and any(st(i) == "done" for i in items):
            describe_groups(m, club, items)
            described = True
        attach_album_covers(club, state, items)
        # 4) narrations, one at a time
        talking = next((i for i in items if i["kind"] == "narration" and st(i) == "narrating"), None)
        if talking:
            ep = club.call("GET", f"/v1/episodes/{state.get(talking['id'])['episode']}")
            n = ep.get("narration") or {}
            if not n.get("active"):
                ok = n.get("stage") == "done"
                state.set(talking["id"], status="done" if ok else "failed", stage=n.get("stage"),
                          seconds=ep.get("audio_seconds"), error=n.get("error") or "")
                say(f"  {'done   ' if ok else 'FAIL   '} narration {talking['id']}: {ep.get('title')} "
                    f"({round((ep.get('audio_seconds') or 0) / 60, 1)} min, {n.get('counts')})")
                talking = None
        if not talking and not paused:
            nxt = next((i for i in items if i["kind"] == "narration" and st(i) is None), None)
            if nxt:
                try:
                    ep = club.call("POST", "/v1/narrations", {"url": nxt["url"]})
                    state.set(nxt["id"], status="narrating", episode=ep["id"])
                    say(f"  started narration {nxt['id']} (episode {ep['id']})")
                except RuntimeError as e:
                    say(f"  FAIL    narration {nxt['id']}: {str(e)[:160]}")
                    state.set(nxt["id"], status="failed", error=str(e)[:200])
        # done?
        waiting = [i for i in items if st(i) in (None, "queued", "narrating", "retry")
                   and not (i["kind"] in ("edit", "video") and state.get(i["source"]).get("status") == "failed")]
        if not waiting:
            break
        time.sleep(8)
    cmd_status(m, items, club, state)


def cmd_status(m, items, club, state):
    tally, failed = {}, []
    for i in items:
        s = state.get(i["id"]).get("status") or "not started"
        tally.setdefault(i["kind"], {}).setdefault(s, 0)
        tally[i["kind"]][s] += 1
        if s == "failed":
            failed.append({"id": i["id"], "error": state.get(i["id"]).get("error")})
    print(json.dumps({"manifest": m["name"], "deployment": club.base, "progress": tally,
                      "failed": failed, "state_file": state.path}, indent=1))


def cmd_retry(m, items, club, state):
    n = 0
    for i in items:
        if state.get(i["id"]).get("status") == "failed":
            fresh = {"try": state.get(i["id"]).get("try", 0) + 1}
            state.data[i["id"]] = fresh if i["kind"] in ("edit", "narration") else {**fresh, "status": "retry"}
            state.set(i["id"])
            n += 1
    print(json.dumps({"reset": n, "next": "run it again"}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["plan", "run", "status", "retry-failed", "pause", "resume"])
    ap.add_argument("manifest", help="A manifest name in scripts/batch/ or a path.")
    ap.add_argument("--instance", "-I", required=True)
    ap.add_argument("--only", default="", help="Kinds, collection/album names or ids, comma-separated.")
    ap.add_argument("--sample", action="store_true", help='Only entries marked "sample": true (and their covers).')
    ap.add_argument("--limit", type=int, default=None, metavar="N",
                    help="At most N songs in all, in manifest order, after the other filters.")
    a = ap.parse_args()
    m = load_manifest(a.manifest)
    everything = flatten(m)
    items = sampled(everything) if a.sample else everything
    items = wanted(items, a.only)
    if a.limit is not None:
        items = limited(items, a.limit)
    club, state = Club(a.instance), State(a.instance, m["name"])
    if a.command in ("pause", "resume"):  # a running `run` notices within a few seconds
        flag = state.path + ".paused"
        open(flag, "w").close() if a.command == "pause" else (os.path.exists(flag) and os.remove(flag))
        say(f"{a.command}d {m['name']} on {a.instance}")
        return
    if m.get("reuse") and a.command == "run":
        reuse(m, items, state, a.instance)
    {"plan": cmd_plan, "run": cmd_run, "status": cmd_status, "retry-failed": cmd_retry}[a.command](m, items, club, state)


if __name__ == "__main__":
    main()
