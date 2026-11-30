#!/usr/bin/env python3
"""Collect a batch's videos into a folder as they finish, cut the short films,
and write down how long everything took.

    scripts/batch/collect.py short-films -I homelab --out "~/some/folder" --watch

Run it next to `run.py run` (or afterwards). Every pass it:

  * downloads each finished video once, under a readable name;
  * when all shots of a story and its score exist, joins the shots and lays
    the score under them (ffmpeg): one short film per story;
  * when a whole series is done, joins its films into one reel;
  * reads every finished job back from the API and rewrites
    `Measurements/metrics.csv` (+ `jobs.jsonl` with the full job records):
    queue wait, render time, GPU, host, seed, size, frames, file size.

Nothing is generated here except one score for the loose clips at the end.
It never re-downloads or re-cuts what is already in the folder.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run  # noqa: E402

FADE_OUT = 1.2


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def safe(s):
    return re.sub(r'[/:\\"*?<>|]+', " ", s).strip()


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def ffmpeg(*args):
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-400:])


def seconds_of(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def join(parts, out, music=None, offset=0.0):
    """Join clips end to end. With `music` (one path or several), replace their
    sound with it: the running time is shared equally between the songs, each
    starting `offset` seconds in and faded. Without, keep the clips' own sound."""
    if isinstance(music, str):
        music = [music]
    n = len(parts)
    ins = [x for p in parts for x in ("-i", p)]
    norm = "".join(f"[{i}:v]scale=1024:576,setsar=1,fps=24,format=yuv420p[v{i}];" for i in range(n))
    if music:
        total = sum(seconds_of(p) for p in parts)
        seg = total / len(music)
        graph = norm + "".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v];"
        for k, path in enumerate(music):
            ins += ["-i", path]
            graph += (f"[{n + k}:a]atrim={offset:.3f}:{offset + seg:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.4,"
                      f"afade=t=out:st={max(0, seg - FADE_OUT):.3f}:d={FADE_OUT}[m{k}];")
        graph += ("".join(f"[m{k}]" for k in range(len(music))) + f"concat=n={len(music)}:v=0:a=1,"
                  f"loudnorm=I=-16:TP=-1.5,apad,atrim=0:{total:.3f}[a]")
    else:
        graph = (norm + "".join(f"[v{i}][{i}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
    tmp = out + ".part.mp4"
    ffmpeg(*ins, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "19",
           "-preset", "medium", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp)
    os.replace(tmp, out)


class Collector:
    def __init__(self, manifest, instance, out):
        self.m = run.load_manifest(manifest)
        self.club = run.Club(instance)
        self.state_args = (instance, self.m["name"])
        self.items = run.flatten(self.m)
        self.out = out
        self.data = os.path.join(out, "Measurements")
        os.makedirs(self.data, exist_ok=True)
        self.jobs_path = os.path.join(self.data, f"{self.m['name']}-jobs.json")
        self.jobs = json.load(open(self.jobs_path)) if os.path.exists(self.jobs_path) else {}
        self.sizes = {}

    def state(self):
        return run.State(*self.state_args)

    # ---- where things go
    def clip_path(self, it):
        if it.get("series"):
            return os.path.join(self.out, safe(it["series"]), "shots", f"{slug(it['story'])}-{it['shot']}.mp4")
        return os.path.join(self.out, "Medley", f"{slug(it['title'].replace(' (moving)', ''))}.mp4")

    def score_path(self, it):
        return os.path.join(self.data, "scores", f"{it['file']}.mp3")

    def film_path(self, series, story):
        return os.path.join(self.out, safe(series), f"{safe(story)}.mp4")

    # ---- one pass
    def job(self, it, st):
        rid = str(st.get("request") or st.get("job"))
        if rid not in self.jobs:
            try:
                j = self.club.call("GET", f"/v1/jobs/{rid}")
            except RuntimeError:
                return None
            if j.get("status") != "PROCESSED":
                return None
            self.jobs[rid] = {"item": it["id"], "kind": it["kind"], "series": it.get("series", ""),
                              "story": it.get("story", ""), "shot": it.get("shot", ""), "prompt": it["prompt"], "job": j}
        return self.jobs[rid]["job"]

    def fetch(self, url, path):
        if os.path.exists(path):
            return False
        os.makedirs(os.path.dirname(path), exist_ok=True)
        blob = self.club.call("GET", url, raw=True)
        with open(path + ".part", "wb") as f:
            f.write(blob)
        os.replace(path + ".part", path)
        return True

    def sweep(self):
        state, news = self.state(), []
        status = lambda i: state.get(i["id"]).get("status")  # noqa: E731
        for it in self.items:
            st = state.get(it["id"])
            if st.get("status") != "done":
                continue
            j = self.job(it, st)
            if not j:
                continue
            if it["kind"] == "video":
                p = self.clip_path(it)
                if self.fetch(j.get("video_url") or st["url"], p):
                    news.append(f"clip   {os.path.relpath(p, self.out)}")
                self.sizes[it["id"]] = os.path.getsize(p)
            elif it["kind"] == "song" and it.get("file"):
                media = [x for x in j.get("media") or [] if x.get("kind") == "audio"]
                url = (media[0]["url"] if media else None) or j.get("output_audio_url")
                if url:
                    self.fetch(url, self.score_path(it))
        # films
        series_names = []
        for ser in self.m.get("series", []):
            name, films, complete = ser["collection"], [], True
            series_names.append(name)
            songs = [i for i in self.items if i.get("series_song") and i.get("series") == name]
            songs_settled = all(status(i) in ("done", "failed") for i in songs)
            song_files = [self.score_path(i) for i in songs if os.path.exists(self.score_path(i))]
            all_shots = []
            for idx, story in enumerate(ser["stories"]):
                shots = [i for i in self.items if i["kind"] == "video" and i.get("story") == story["title"] and i.get("series") == name]
                score = next((i for i in self.items if i["kind"] == "song" and i.get("story") == story["title"]), None)
                settled = all(status(i) in ("done", "failed") or status(next(x for x in self.items if x["id"] == i["source"])) == "failed"
                              for i in shots) and (not score or status(score) in ("done", "failed")) and songs_settled
                all_shots += [self.clip_path(i) for i in shots if os.path.exists(self.clip_path(i))]
                film = self.film_path(name, story["title"])
                if not os.path.exists(film):
                    have = [self.clip_path(i) for i in shots if os.path.exists(self.clip_path(i))]
                    if not settled or len(have) < 2:
                        complete = False
                        continue
                    music, offset = (self.score_path(score) if score and os.path.exists(self.score_path(score)) else None), 0.0
                    if not music and song_files:  # a slice of one of the series songs
                        music = song_files[idx % len(song_files)]
                        offset = 4.0 + 16.0 * (idx // len(song_files))
                    join(have, film, music, offset)
                    news.append(f"film   {os.path.relpath(film, self.out)} ({len(have)} shots, {'score' if music else 'own sound'})")
                films.append(film)
            reel = os.path.join(self.out, f"{safe(name)} - all stories.mp4")
            if complete and films and not os.path.exists(reel):
                if song_files:  # every shot in order, the songs running underneath
                    join(all_shots, reel, song_files)
                else:
                    join(films, reel)
                news.append(f"reel   {os.path.basename(reel)}")
        # everything, end to end
        if self.m.get("film_title") and series_names:
            reels = [os.path.join(self.out, f"{safe(n)} - all stories.mp4") for n in series_names]
            whole = os.path.join(self.out, f"{safe(self.m['film_title'])}.mp4")
            if all(os.path.exists(r) for r in reels) and not os.path.exists(whole):
                join(reels, whole)
                news.append(f"film   {os.path.basename(whole)}")
        # the loose clips, to one score
        loose = [i for i in self.items if i["kind"] == "video" and not i.get("series")]
        medley = os.path.join(self.out, "Medley - all clips.mp4")
        if loose and not os.path.exists(medley) and all(status(i) in ("done", "failed") for i in loose):
            have = [self.clip_path(i) for i in loose if os.path.exists(self.clip_path(i))]
            if have:
                join(have, medley, self.medley_score(len(have) * 5 + 5))
                news.append(f"reel   {os.path.basename(medley)}")
        self.write_metrics()
        return news

    def medley_score(self, seconds):
        path = os.path.join(self.data, "scores", "medley.mp3")
        if os.path.exists(path):
            return path
        try:
            r = self.club.call("POST", "/v1/music/generations", {
                "model": self.m["music_model"], "lyrics": "[instrumental]", "audio_duration": max(30, seconds),
                "prompt": "bright cinematic montage music, driving piano and strings with light percussion, uplifting, instrumental, no vocals",
                "title": "Medley (score)", "async": True, "visibility": self.m.get("visibility", "PRIVATE"),
                "collection": self.m.get("scores_album", "Scores")},
                headers={"Idempotency-Key": f"batch:{self.m['name']}:medley-score"})
            rid = int(r.get("job_id") or r.get("id") or r.get("request_id"))
            for _ in range(120):
                j = self.club.call("GET", f"/v1/jobs/{rid}")
                if j.get("status") == "PROCESSED":
                    self.jobs[str(rid)] = {"item": "medley-score", "kind": "song", "series": "", "story": "Medley", "shot": "",
                                           "prompt": "medley score", "job": j}
                    self.fetch([x for x in j["media"] if x["kind"] == "audio"][0]["url"], path)
                    return path
                if j.get("status") in ("FAILED", "CANCELED"):
                    break
                time.sleep(5)
        except (RuntimeError, KeyError, IndexError, TypeError):
            pass
        return None

    def write_metrics(self):
        json.dump(self.jobs, open(self.jobs_path, "w"))
        cols = ["item", "kind", "series", "story", "shot", "request_id", "title", "model", "gpu", "host", "queued_at",
                "started_at", "finished_at", "wait_s", "run_s", "latency_s", "attempts", "seed", "width", "height", "fps",
                "frames", "media_seconds", "file_bytes", "prompt"]
        rows = []
        for rid, rec in self.jobs.items():
            j = rec["job"]
            v, im = j.get("video") or {}, j.get("image") or {}
            q, s, f = ts(j.get("queued_at")), ts(j.get("started_at")), ts(j.get("finished_at"))
            rows.append({
                "item": rec["item"], "kind": rec["kind"], "series": rec["series"], "story": rec["story"], "shot": rec["shot"],
                "request_id": rid, "title": j.get("title"), "model": j.get("model_name"), "gpu": j.get("gpu_label"),
                "host": (j.get("host") or {}).get("host_id"), "queued_at": j.get("queued_at"), "started_at": j.get("started_at"),
                "finished_at": j.get("finished_at"), "wait_s": round(s - q, 1) if q and s else "",
                "run_s": round(f - s, 1) if s and f else "", "latency_s": round((j.get("latency_ms") or 0) / 1000, 1) or "",
                "attempts": j.get("attempts"), "seed": v.get("seed", im.get("seed")), "width": v.get("width"),
                "height": v.get("height"), "fps": v.get("fps"), "frames": v.get("num_frames"),
                "media_seconds": v.get("seconds") or j.get("audio_seconds") or "", "file_bytes": self.sizes.get(rec["item"], ""),
                "prompt": rec["prompt"]})
        rows.sort(key=lambda r: r["queued_at"] or "")
        with open(os.path.join(self.data, f"{self.m['name']}-metrics.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, cols)
            w.writeheader()
            w.writerows(rows)

    def finished(self):
        state = self.state()
        by = {i["id"]: i for i in self.items}
        for i in self.items:
            s = state.get(i["id"]).get("status")
            if s in ("done", "failed"):
                continue
            if i.get("source") and state.get(by[i["source"]]["id"]).get("status") == "failed":
                continue
            return False
        return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("manifest")
    ap.add_argument("--instance", "-I", required=True)
    ap.add_argument("--out", required=True, help="folder to fill")
    ap.add_argument("--watch", action="store_true", help="keep going until the batch has finished")
    a = ap.parse_args()
    c = Collector(a.manifest, a.instance, os.path.expanduser(a.out))
    while True:
        done = c.finished()
        try:
            for line in c.sweep():
                run.say(" ", line)
        except RuntimeError as e:
            run.say("  problem:", str(e)[:300])
        if done or not a.watch:
            break
        time.sleep(20)
    run.say(f"  {len(c.jobs)} jobs measured -> {c.data}")


if __name__ == "__main__":
    main()
