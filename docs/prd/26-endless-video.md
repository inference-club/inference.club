# PRD 26 — Endless: a video that swallows its own tail

Status: **in build on `feat/endless-video`** (2026-12-19).

## The idea

Say "make me a video about X, 40 scenes" and walk away. The club makes one
picture, turns it into a five-second clip, takes the clip's **last frame**,
looks at it, decides what happens next, and uses that frame as the first frame
of the next clip. Then again. The result is one long, continuous video that
nobody storyboarded: it found its own way, with dice deciding which of many
good ideas it followed.

Every picture, clip, look and thought is an ordinary inference request, so a
finished video comes with its whole trace: which model, which prompt, which
parameters, which twenty ideas were on the table and which one the dice chose.

## Who decides what

Three parties, each doing what it is good at:

| Decides | Who | Why |
|---|---|---|
| What *could* happen next (many ideas), how to word a prompt, what a frame shows, whether a frame is going soft | **Language/vision model** (Qwen, hot temperature for ideas, cool for prompts and checks) | Creative and perceptual work |
| What *kind* of thing happens (carry on / camera change / cut / callback), how bold it is, which stimulus cards are dealt, **which idea wins** | **Python `random`**, seeded, every draw recorded | A model asked to "pick one" picks the same safe one every time. The model never chooses. |
| Order of work, waiting for GPUs, retries, surviving restarts, the trace | **A state machine in the backend** (Celery + the existing job queue) | A run lasts hours. It must survive a worker restart and never hold a worker hostage. |

### Where an agent harness (Hermes) fits

Not inside the loop. A chat-style agent babysitting a six-hour loop loses its
context, its place and the night's work when anything restarts, and our local
models have a small context window. The loop is a durable server feature whose
*every creative decision is still made by a model*.

Hermes sits **on top**, as the director: through the club's MCP server and the
`ic.py` skill it can start runs, read them, steer them with a note ("bring the
city closer"), extend them, and afterwards cut a finished film (HyperFrames
titles, narration, music). That is phase 2 and needs no new container: Hermes
already talks to the club over `/mcp` with an API key.

## The loop

Scene 0 (opening) starts at *ideate*; the user may instead supply a start
picture. Every later scene runs the whole list.

1. **look** — vision model reads the previous scene's last frame. JSON back:
   `subject, setting, camera, light, mood, motion_hint, quality (0-100),
   usable, problems[]`. This is both "where are we" and the quality check;
   quality means "how good is this as the first frame of a new clip".
2. **dice** (Python, no model) — draws, with the scene's own seeded RNG:
   - `kind`: `continue` · `camera` · `cut` · `callback` (weights in settings;
     `callback` only once there are 4+ scenes; never two `cut`s in a row)
   - `boldness`: `subtle` · `clear` · `bold`
   - 3 **stimulus cards** from a built-in deck of ~120 (weather turns, a thing
     enters frame, time jumps an hour, scale shifts, reflection, a light source
     changes, the camera drops low…). Cards are suggestions the model may use.
3. **ideate** — language model, hot (default temperature 1.15), gets: the brief,
   the last ~12 chosen beats, the look, the dealt kind/boldness/cards, any
   steering notes, and "do not repeat these". It returns **N options** (default
   20) as JSON: `{title, beat, why}`. Bad JSON or too few options → one retry;
   still short → carry on with what parsed (at least 3) or fail the scene.
4. **pick** (Python) — `rng.randrange(len(options))`. Stored: seed, index,
   count. The picked option is the scene's **beat**.
5. **write** — language model, cool (0.6), turns the beat into the LTX prompt
   (one flowing paragraph: subject, action over the five seconds, camera move,
   light, sound) and, for `cut`/`callback`, an image prompt plus which earlier
   scenes' frames to use as references (max 3).
6. **frame** — the clip's first frame:
   - `continue`/`camera`: the previous last frame, as is — unless the refresh
     policy says otherwise (`never` · `auto` (default: when the look's quality
     is under the threshold, default 70) · `every_n` · `always`). A refresh is a
     FLUX Klein edit of that frame with a fixed "same picture, restored"
     prompt. Both frames are kept so the trace shows before and after.
   - A frame beyond a touch-up (quality under `refresh.recut_below`, default
     45, or `usable: false`) turns a `continue`/`camera` scene into a `cut`,
     even right after a cut, recorded as `draw.forced: "unusable_frame"`; it is
     painted from the most recent good earlier frames.
   - `cut`/`callback`: FLUX Klein makes a new picture from the image prompt,
     with the chosen earlier frames as reference images (that is how a
     character or place comes back).
   - Pictures are never larger than 1344x768 (the image server falls over above that).
7. **film** — LTX-2.5 image-to-video from that frame (`image: asset:<id>`),
   default 5 s, 1024x576, 24 fps. Seed, steps, guidance and quality come from
   settings; the seed is random per scene and recorded.
8. **last frame** — FFmpeg on the worker pulls the clip's final frame into an
   image asset. Not an inference request; recorded as a local step with timing.

Then the next scene, until the run has made its target number of scenes. A run
that reaches its target is `done`, and can be **extended** by any number of
scenes at any time: that is the "never-ending" part. A cut is still continuous
in the sense that matters: the story context carries over, and callbacks reuse
real earlier frames.

**Assemble** (any time, repeatable): FFmpeg joins the clips in order (dropping
the duplicated first frame of each clip after the first), optionally lays a
chosen song from the member's library underneath (looped or trimmed, faded
out), and stores one MP4. The page can also play the clips back to back
without assembling.

## Durability rules

- A run is advanced by a function `advance(run)` that does the next small thing
  and returns. It never sleeps waiting for a job. Model calls are **async jobs**
  (`jobs.enqueue_job`), so they queue for GPUs like everything else and show up
  in the queue page. When a job finishes, the job hook calls `advance` again.
  A beat tick re-advances runs that have gone quiet (lost hook, restart).
- `advance` takes a short cache lease per run so two workers never advance the
  same run at once, and every step is idempotent (a step row exists before its
  job is enqueued; a redelivered advance finds it and waits).
- One run per member is `running` at a time; others wait as `queued` in the
  order they were made. That is what makes "queue five experiments overnight"
  work.
- A failed job is retried by the job queue (3 attempts). A step that still
  fails is retried once as a fresh step; after that the scene is marked failed
  and the run **skips forward**: the next scene starts from the last good
  frame. Three failed scenes in a row stop the run with `error`.
- Pause, resume, stop: pause finishes the step in flight and waits; stop does
  the same and marks the run `stopped` (extendable later).

## Data

Three tables (one migration). Kept in their own module
(`apps/inference/endless_models.py`, imported from `models.py` with one line) so
this branch touches shared files as little as possible.

**EndlessVideo** — `public_id`, `user`, `title`, `brief`, `status`
(`queued|running|paused|stopped|done|error`), `target_scenes`, `seed`
(64-bit, random unless given), `settings` (JSON, below), `notes` (JSON list of
steering notes: `{text, from_scene, at}`), `state` (JSON: short event log,
error text, consecutive failures), `film` (FK MediaAsset, the assembled MP4),
`cover` (FK MediaAsset, first frame), `visibility`, `started_at`,
`finished_at`, timestamps.

**EndlessScene** — `video` FK, `index`, `status`
(`pending|running|done|failed`), `kind`, `boldness`, `cards` (JSON), `look`
(JSON), `options` (JSON list), `picked` (int), `draw` (JSON: seed string,
weights used, raw draws), `beat`, `video_prompt`, `image_prompt`,
`reference_scenes` (JSON list of indexes), `start_frame` / `refreshed_from` /
`clip` / `last_frame` (FK MediaAsset, nullable), `frame_source`
(`generated|carried|refreshed|cut`), `seconds`, `error`, timestamps.

**EndlessStep** — `scene` FK, `kind`
(`look|ideate|write|frame|refresh|film|last_frame`), `attempt`, `status`,
`job` (FK InferenceRequest, null for local steps), `detail` (JSON: what was
asked and what came back, trimmed), `started_at`, `finished_at`.

### Settings (all optional; defaults in code)

```jsonc
{
  "models": {"language": "", "vision": "", "image": "", "video": "ltx-2.5"}, // "" = first reachable
  "clip": {"seconds": 5, "width": 1024, "height": 576, "fps": 24,
           "quality": "fast", "steps": null, "guidance": null, "image_strength": null,
           "negative_prompt": ""},
  "image": {"steps": null, "guidance": null},
  "ideas": {"count": 20, "temperature": 1.15, "top_p": 0.95},
  "writing": {"temperature": 0.6},
  "dice": {"continue": 55, "camera": 22, "cut": 13, "callback": 10,
           "subtle": 35, "clear": 45, "bold": 20, "cards": 3},
  "refresh": {"policy": "auto", "threshold": 70, "every": 4, "recut_below": 45},
  "style": ""          // appended to every picture and clip prompt
}
```

Unknown keys are rejected; numbers are range-checked (scenes 1–500 per
request, options 3–40, seconds 2–10, temperature 0–2).

## API (`/v1`, token or session, full members only)

| | |
|---|---|
| `POST /v1/endless` | `{brief, title?, scenes=12, start_image?: "asset:<id>", seed?, settings?}` → 201, the run |
| `GET /v1/endless` | the member's runs, newest first (summary shape, paginated) |
| `GET /v1/endless/{id}` | the run with every scene and step (the trace) |
| `PATCH /v1/endless/{id}` | `title`, `visibility` |
| `DELETE /v1/endless/{id}` | stops it if running, then deletes the run (its requests and media stay in the library) |
| `POST /v1/endless/{id}/extend` | `{scenes}` → raises the target; a `done`/`stopped` run is queued again |
| `POST /v1/endless/{id}/steer` | `{text}` → a note that applies from the next ideate on |
| `POST /v1/endless/{id}/pause` · `/resume` · `/stop` | |
| `POST /v1/endless/{id}/assemble` | `{music?: "asset:<id>"}` → 202; `film` appears on the run when ready |
| `GET /v1/endless/defaults` | default settings, the dice weights, the card deck size, the models that would be used |

Run summary: `id, title, brief, status, target_scenes, scenes_done, seconds,
cover_url, film_url, created, started_at, finished_at, error, current
{scene, step}`. Full run adds `seed, settings, notes, events, scenes[]`. Each
scene: all fields above with asset fields as `{id, url}`; each step:
`kind, attempt, status, started_at, finished_at, seconds, request
{id, model, inference_type, status}` (the id links to the request page) and
`detail`.

Also: MCP tools `endless_start`, `endless_status`, `endless_steer`,
`endless_extend`, `endless_assemble` in `mcp_server.py`, and `ic.py endless …`
in the skill. The OpenAPI spec is updated with the code.

## Pages

- `/dashboard/endless` — make one (brief, how many scenes, optional start
  picture, an "under the hood" panel for settings) and a gallery of runs with
  live status. Reached from the playground's tab row and the dashboard nav.
- `/dashboard/endless/{id}` — the viewer.
  - A player that plays the clips back to back as one video (and the assembled
    film when there is one), with the current scene's beat as a caption.
  - A film strip of scenes; the one playing is highlighted; a pending scene
    shows what step it is on.
  - A trace panel for the selected scene: the look, the dice (kind, boldness,
    cards), **all the options with the chosen one marked**, the prompts, the
    frames (start, last, and before/after when refreshed), and each step with
    its model, parameters, time taken and a link to the request.
  - Controls: steer (a note), pause/resume, stop, add scenes, assemble (with a
    song picker), share visibility.
  - Works at 375, 768 and 1440; both themes; every string in all seven locales.

## The feedback loop (how prompts get better)

Every run stores what it was asked and how each frame scored (`look.quality`,
`problems`). `scripts/endless/report.py <id…>` prints per-run tables: quality
by scene index (does it decay?), how often a refresh fired and what it bought,
time per step, which kinds/cards led to low-scoring frames. Prompt templates
live in one file (`endless_prompts.py`) with a `PROMPT_VERSION` stamped on
every run, so overnight experiments with different templates or settings can
be compared the next morning.

## Not in this build

- Hermes cutting the film with HyperFrames (phase 2; the trace endpoint is the
  edit list it needs).
- Narration and generated music inside the loop (one machine cannot run the
  song model and the language model at once; assemble uses an existing song).
- Audio-driven clips (LTX-2.5 `a2v`) for real music videos.
- Public sharing page for a run (the film itself is a normal shareable video).
