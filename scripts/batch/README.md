# Batches

A batch is a manifest of things to make, plus a runner that sends it to a
deployment through the club's queue and survives being stopped.

- `first-night.json`: 64 pictures in eight themed collections, 8 edits of
  some of them, 18 songs in four albums (each with cover art), and 12
  articles to narrate.
- `run.py`: `plan` (sends nothing), `run`, `status`, `retry-failed`.

```bash
scripts/batch/run.py plan first-night --instance homelab
scripts/batch/run.py run first-night --instance homelab
scripts/batch/run.py run first-night --instance homelab --only images
scripts/batch/run.py run first-night --instance homelab --only "Tiny Workers,Night Drive"
scripts/batch/run.py status first-night --instance homelab
```

## How it stays safe to rerun

- Every picture, cover and song is submitted with `async: true` and an
  `Idempotency-Key`, so a repeat returns the same job.
- At most 24 jobs are outstanding at once; the club's queue decides when each
  GPU takes the next one.
- Progress is written to `~/.config/inference-club/batches/<instance>-<name>.json`
  after every step. Stop the script whenever you like; `run` continues.
- A song waits for its cover and an edit waits for its source picture.
- Articles are narrated one at a time, because they share the voice model.
- `retry-failed` clears failures so the next `run` tries them again.

## Where things end up

- Each picture is filed in its collection, each song in its album (a
  collection too), edits in "Remixes". Collections get their descriptions.
- Everything is created with the manifest's `visibility` (`PRIVATE`:
  members only). Share a collection from its page when you like it.
- Narrations appear under Narrate. They are other people's writing, so they
  stay private.

## Writing a manifest

```json
{
  "name": "my-batch", "visibility": "PRIVATE",
  "image_model": "flux-3-image-klein-fp8", "music_model": "acestep-v15-turbo",
  "collections": [{"name": "…", "description": "…", "images": [{"id": "…", "title": "…", "prompt": "…", "size": "1024x1024"}]}],
  "edits": {"collection": "Remixes", "items": [{"id": "…", "title": "…", "source": "<image id>", "prompt": "…"}]},
  "albums": [{"name": "…", "songs": [{"id": "…", "title": "…", "prompt": "<style>", "duration": 120, "lyrics": "[instrumental]", "cover": "<image prompt>"}]}],
  "narrations": {"items": [{"id": "…", "url": "https://…", "title": "…", "words": 900}]}
}
```

Ids must be unique across the manifest; they are what the state file tracks.

## Short films

A manifest can also hold picture-to-video work:

- `clips`: single pictures, each followed by a video that starts from it.
- `series`: stories of a few shots. The first shot is drawn; later shots are
  edits of it, so the character and style carry over. Every shot becomes a
  video and every story gets an instrumental score, with the first shot as its
  cover.

`collect.py` runs beside (or after) `run.py`. It downloads each finished video
once under a readable name, joins a story's shots over its score into one film
(ffmpeg), joins a series into a reel, and reads every finished job back from
the API into `Measurements/<name>-metrics.csv`: queue wait, render time, GPU,
host, seed, frame size and count, file size, prompt.

```bash
scripts/batch/run.py run short-films -I homelab
scripts/batch/collect.py short-films -I homelab --out ~/some/folder --watch
```
