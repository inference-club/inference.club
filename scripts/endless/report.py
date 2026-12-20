#!/usr/bin/env python3
"""Read Endless runs and say how they went, so the next night's prompts and
settings can be better than last night's (PRD 26, "the feedback loop").

    scripts/endless/report.py <run-id> [<run-id> …] --instance homelab
    scripts/endless/report.py --all --instance homelab          # your recent runs
    scripts/endless/report.py <id> --json                       # numbers, no tables

For each run it prints:

  - quality by scene: the vision model's 0-100 score for each frame, read when
    the next scene looks at it (does the picture decay over a long run?), with
    the slope per 10 scenes
  - refreshes: how often one fired and what it bought (the score of the frame
    the refreshed scene produced, against scenes that were not refreshed)
  - time per step: count, median, mean and worst seconds for look, ideate,
    write, frame, refresh, film and last_frame
  - which scene kinds, boldness levels and stimulus cards led to low-scoring
    frames
  - failures and the steering notes

With several runs it ends with one comparison line per run (prompt version,
settings that differ from the defaults, mean quality, decay), which is the
point: overnight experiments compared the next morning.

Deployments are the CLI's saved instances (``ic.py instance add …``), or
INFERENCE_CLUB_BASE_URL + INFERENCE_CLUB_API_KEY in the environment.
Standard library only.
"""

import argparse
import json
import os
import statistics
import sys
import urllib.error
import urllib.request

CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                      "inference-club", "instances.json")
STEP_KINDS = ("look", "ideate", "write", "frame", "refresh", "film", "last_frame")


class Club:
    def __init__(self, name=None):
        base = os.environ.get("INFERENCE_CLUB_BASE_URL")
        key = os.environ.get("INFERENCE_CLUB_API_KEY") or os.environ.get("INFERENCE_CLUB_TOKEN")
        if name or not (base and key):
            try:
                with open(CONFIG) as fh:
                    cfg = json.load(fh)
            except (OSError, ValueError):
                cfg = {"instances": {}}
            name = name or cfg.get("default")
            inst = (cfg.get("instances") or {}).get(name or "")
            if not inst:
                sys.exit("No deployment: pass --instance NAME (see ic.py instance add) or set "
                         "INFERENCE_CLUB_BASE_URL and INFERENCE_CLUB_API_KEY.")
            base, key = inst["base_url"], inst["api_key"]
        base = base.rstrip("/")
        self.base = base[:-3] if base.endswith("/v1") else base
        self.key = key

    def get(self, path):
        req = urllib.request.Request(self.base + path, headers={
            "Authorization": f"Bearer {self.key}", "Accept": "application/json",
            "User-Agent": "inference-club-endless-report/1"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            sys.exit(f"GET {path}: HTTP {e.code} {e.read()[:200]!r}")
        except urllib.error.URLError as e:
            sys.exit(f"Could not reach {self.base}: {e.reason}")


# --- numbers ------------------------------------------------------------------


def _mean(xs):
    return statistics.fmean(xs) if xs else None


def _slope(points):
    """Least-squares slope of (x, y) points, or None."""
    if len(points) < 3:
        return None
    mx = _mean([p[0] for p in points])
    my = _mean([p[1] for p in points])
    den = sum((x - mx) ** 2 for x, _ in points)
    return sum((x - mx) * (y - my) for x, y in points) / den if den else None


def _fmt(v, nd=1):
    if v is None:
        return "-"
    return f"{v:.{nd}f}" if isinstance(v, float) else str(v)


def _table(rows, headers):
    rows = [[_fmt(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h)
              for i, h in enumerate(headers)]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    out = [line, "  ".join("-" * w for w in widths)]
    out += ["  ".join(c.ljust(w) for c, w in zip(r, widths)) for r in rows]
    return "\n".join(out)


def analyse(run):
    scenes = sorted(run.get("scenes") or [], key=lambda s: s["index"])
    by_index = {s["index"]: s for s in scenes}
    threshold = ((run.get("settings") or {}).get("refresh") or {}).get("threshold", 62)

    # The score a scene's *outcome* got: the look of the next scene that read
    # this scene's last frame (failed scenes are skipped over, so walk on).
    done = [s for s in scenes if s["status"] == "done"]
    outcome = {}
    for a, b in zip(done, done[1:]):
        q = (b.get("look") or {}).get("quality")
        if isinstance(q, (int, float)):
            outcome[a["index"]] = q

    quality = []
    for s in scenes:
        look = s.get("look") or {}
        quality.append({
            "index": s["index"], "status": s["status"], "kind": s.get("kind"),
            "boldness": s.get("boldness"), "seen_quality": look.get("quality"),
            "outcome_quality": outcome.get(s["index"]),
            "refreshed": s.get("frame_source") == "refreshed",
            "problems": look.get("problems") or [],
        })
    pts = [(q["index"], q["seen_quality"]) for q in quality
           if isinstance(q["seen_quality"], (int, float))]
    slope = _slope(pts)

    fired = [s for s in scenes if ((s.get("draw") or {}).get("refresh") or {}).get("fire")]
    decided = [s for s in scenes if (s.get("draw") or {}).get("refresh")]
    ref_out = [outcome[s["index"]] for s in fired if s["index"] in outcome]
    plain_out = [outcome[s["index"]] for s in decided
                 if s not in fired and s["index"] in outcome]
    ref_before = [((s.get("draw") or {}).get("refresh") or {}).get("quality") for s in fired]
    ref_gain = [outcome[s["index"]] - b for s, b in zip(fired, ref_before)
                if s["index"] in outcome and isinstance(b, (int, float))]

    times = {k: [] for k in STEP_KINDS}
    for s in scenes:
        for st in s.get("steps") or []:
            if st.get("seconds") is not None and st.get("kind") in times:
                times[st["kind"]].append(st["seconds"])
    scene_secs = []
    for s in scenes:
        if s["status"] == "done" and s.get("started_at") and s.get("finished_at"):
            scene_secs.append(_iso_seconds(s["finished_at"]) - _iso_seconds(s["started_at"]))

    def groups(key):
        out = {}
        for s in done:
            if s["index"] not in outcome:
                continue
            vals = s.get(key) or []
            for v in (vals if isinstance(vals, list) else [vals]):
                out.setdefault(str(v), []).append(outcome[s["index"]])
        return out

    return {
        "id": run.get("id"), "title": run.get("title"), "status": run.get("status"),
        "prompt_version": run.get("prompt_version"), "seed": run.get("seed"),
        "scenes": len(scenes), "done": len(done),
        "failed": [{"index": s["index"], "error": s.get("error")} for s in scenes
                   if s["status"] == "failed"],
        "quality": quality, "mean_quality": _mean([p[1] for p in pts]),
        "slope_per_10": slope * 10 if slope is not None else None,
        "threshold": threshold,
        "refresh": {"decided": len(decided), "fired": len(fired),
                    "outcome_refreshed": _mean(ref_out), "outcome_not": _mean(plain_out),
                    "mean_gain": _mean(ref_gain)},
        "times": {k: v for k, v in times.items() if v},
        "scene_seconds": _mean(scene_secs),
        "by_kind": groups("kind"), "by_boldness": groups("boldness"), "by_card": groups("cards"),
        "notes": [n.get("text") for n in run.get("notes") or []],
        "settings": run.get("settings") or {},
    }


def _iso_seconds(s):
    from datetime import datetime

    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _group_rows(groups, threshold, limit=None):
    rows = []
    for name, vals in groups.items():
        low = sum(1 for v in vals if v < threshold)
        rows.append([name[:60], len(vals), _mean(vals), min(vals), low])
    rows.sort(key=lambda r: (r[2] if r[2] is not None else 999))
    return rows[:limit] if limit else rows


def print_report(a):
    print(f"\n=== {a['title']}  ({a['id']}, {a['status']}, prompts {a['prompt_version']}, "
          f"seed {a['seed']})")
    print(f"{a['done']} of {a['scenes']} scenes done, {len(a['failed'])} failed. "
          f"Mean frame quality {_fmt(a['mean_quality'])}, "
          f"change per 10 scenes {_fmt(a['slope_per_10'])}.")
    print("\nQuality by scene (seen = the frame this scene started from; "
          "outcome = the frame it produced)")
    print(_table([[q["index"], q["status"], q["kind"], q["boldness"], q["seen_quality"],
                   q["outcome_quality"], "yes" if q["refreshed"] else "",
                   "; ".join(q["problems"])[:50]] for q in a["quality"]],
                 ["scene", "status", "kind", "bold", "seen", "outcome", "refresh", "problems"]))
    r = a["refresh"]
    print(f"\nRefresh: fired {r['fired']} of {r['decided']} times. Outcome quality after a "
          f"refresh {_fmt(r['outcome_refreshed'])}, without {_fmt(r['outcome_not'])}; "
          f"mean gain over the score that triggered it {_fmt(r['mean_gain'])}.")
    print("\nTime per step (seconds)")
    print(_table([[k, len(v), statistics.median(v), _mean(v), max(v)]
                  for k, v in a["times"].items()], ["step", "n", "median", "mean", "max"]))
    print(f"Mean time per finished scene: {_fmt(a['scene_seconds'])} s")
    t = a["threshold"]
    for title, key, limit in (("kind", "by_kind", None), ("boldness", "by_boldness", None),
                              ("card (lowest first)", "by_card", 12)):
        if a[key]:
            print(f"\nOutcome quality by {title} (low = under {t})")
            print(_table(_group_rows(a[key], t, limit), [title.split()[0], "n", "mean", "min", "low"]))
    if a["failed"]:
        print("\nFailed scenes")
        for f in a["failed"]:
            print(f"  {f['index']}: {f['error']}")
    if a["notes"]:
        print("\nNotes: " + " | ".join(a["notes"]))


def _diff(settings, defaults, prefix=""):
    out = []
    for k, v in (settings or {}).items():
        d = (defaults or {}).get(k)
        if isinstance(v, dict) and isinstance(d, dict):
            out += _diff(v, d, f"{prefix}{k}.")
        elif v != d:
            out.append(f"{prefix}{k}={v}")
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("ids", nargs="*", help="Run ids.")
    p.add_argument("--instance", "-I", help="Saved deployment (ic.py instance add …).")
    p.add_argument("--all", action="store_true", help="Your most recent runs.")
    p.add_argument("--limit", type=int, default=10, help="With --all: how many (default 10).")
    p.add_argument("--json", action="store_true", help="Print the numbers as JSON.")
    a = p.parse_args()
    club = Club(a.instance)
    ids = list(a.ids)
    if a.all:
        listing = club.get(f"/v1/endless?limit={a.limit}")
        ids += [r["id"] for r in listing.get("data") or []]
    if not ids:
        p.error("give run ids or --all")
    defaults = (club.get("/v1/endless/defaults") or {}).get("settings") or {}
    reports = [analyse(club.get(f"/v1/endless/{rid}")) for rid in ids]
    if a.json:
        print(json.dumps(reports, indent=1))
        return
    for r in reports:
        print_report(r)
    if len(reports) > 1:
        print("\n=== Comparison")
        print(_table([[r["id"], r["prompt_version"], r["done"], len(r["failed"]),
                       r["mean_quality"], r["slope_per_10"], r["refresh"]["fired"],
                       r["scene_seconds"], ", ".join(_diff(r["settings"], defaults))[:70] or "-"]
                      for r in reports],
                     ["run", "prompts", "done", "failed", "quality", "per10", "refresh",
                      "s/scene", "settings changed"]))


if __name__ == "__main__":
    main()
