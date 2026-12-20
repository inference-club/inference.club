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

- `rhythm-atlas.json`: 178 percussion-only rhythms of the world (40 s each)
  in 18 families, from jazz ride cymbals to Polynesian log drums.
- `style-atlas.json`: 139 instrumental music styles (90 s each) in 18
  families, from ragtime to dark ambient.

Both are libraries for learning the vocabulary. Each entry is titled with the
plain name of the rhythm or style, and a curated few are marked `sample`:

```bash
scripts/batch/run.py plan rhythm-atlas -I homelab --sample           # 36 rhythms, one or two per family
scripts/batch/run.py run  rhythm-atlas -I homelab --sample --limit 4 # a quick test: 4 songs
scripts/batch/run.py run  style-atlas  -I homelab --only "Brazil"
```

- `--sample` keeps only entries marked `"sample": true` (with their covers,
  and the album cover of any album that still has a song).
- `--limit N` keeps at most N songs, in manifest order, after `--sample` and
  `--only`. Pictures, edits, videos and narrations are not counted or cut.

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

Optional fields:

- On an album: `cover` (an image prompt). The picture is made first and set
  as the album collection's cover once the collection exists. `slug` names
  it in the state file (`album-<slug>-cover`); `description` becomes the
  collection's description.
- On a song: `bpm` (integer; sent as the API's `bpm`, which ACE-Step uses as
  a tempo hint), `tags` (an array of `facet:value` strings, sent as `tags`;
  a server that does not know the field ignores it) and `sample` (true or
  false, for `--sample`). The song's `title` is always sent.

The atlases tag every song with `kind`, `family` (the album slug), `style`,
`region`, `instrument`, `mood` and `meter`, lowercase and kebab-case, for
example `region:cuba`, `instrument:congas`, `meter:6-8`.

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

`"image_upsample": false` at the top of a manifest sends every picture and
cover with `upsample: false`, so the image model paints the prompt as written.
Use it when the prompts are already detailed, or when the language model the
upsampler borrows is parked (each picture otherwise waits out a long timeout).
