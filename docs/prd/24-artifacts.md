# PRD 24 — Artifacts

Status: V0 implemented (branch `feat/artifacts`).

## Why

Claude's artifacts are the nicest way to see what a model can make: ask for a
thing, watch the code arrive, and get a live page you can open full screen and
share. inference.club runs the models that can do this (Qwen 4 writes good
three.js, SVG and canvas code) and the models that make the media around it
(FLUX images, LTX video, ACE-Step music, Dia voices). An artifact here puts
them together: **an article you write with the club's models, mixing prose,
generated images and video, and live HTML experiences that go full screen.**

## What a person can do

1. Open **Artifacts** in the sidebar and press **New artifact**.
2. Either describe the whole thing ("an explainer on how black holes bend
   light, with a diagram and an interactive simulation") and press **Draft with
   AI**, or build it block by block.
3. Blocks:
   - **Text** — Markdown.
   - **Image** — generate from a prompt with an image model, or pick one of
     your earlier generations.
   - **Video** — generate from a prompt (queued as a job, the block fills in
     when it's done), or pick an earlier video.
   - **Audio** — pick an earlier song, voice or narration.
   - **HTML** — describe an experience; an LLM writes a self-contained HTML
     page (three.js, SVG, canvas, CSS) that streams in live, previews in a
     sandbox, and can be refined ("make the planets glow"), edited by hand,
     opened full screen, or opened on its own page.
4. **Preview** the finished article, set who can see it (only me / members /
   anyone with the link / public), and share the link `/a/<id>`. A single HTML
   block can be shared as a full-window page at `/a/<id>/play/<block>`.

## Design

### Data

`Artifact` (one row per article):

| field | notes |
|---|---|
| `user` | owner |
| `public_id` | opaque id used in every URL, also the capability for UNLISTED |
| `title`, `summary` | summary feeds the share card |
| `blocks` | JSON list of blocks (below) |
| `visibility` | same four tiers as everything else; **defaults to only me** |
| `model` | the LLM last used to write it (prefill for the next edit) |

Blocks are `{id, type, ...}`:

- `text`: `markdown`
- `image`: `url`, `prompt`, `model`, `caption`, `alt`
- `video`: `url`, `prompt`, `model`, `caption`, `job_id` (while queued)
- `audio`: `url`, `caption`, `title`
- `html`: `html`, `prompt`, `model`, `title`, `caption`, `aspect`
  (`16/9`, `4/3`, `1/1`, `3/4`, `tall`)

The server validates shape and size (≤ 200 blocks, ≤ 600 KB per HTML block,
≤ 2 MB per artifact) and drops unknown keys. Media is stored by URL: the
generations stay where they already live (MediaAsset), so the artifact is a
lightweight document that points at them.

### API (session-authenticated, `/api/inference/artifacts/`)

- `GET /` — my artifacts (slim cards: no blocks).
- `POST /` — create.
- `GET /<public_id>/` — one artifact, if the viewer may see it (anyone, for
  PUBLIC/UNLISTED; members for PRIVATE; the owner always). `can_edit` tells
  the client whether to show the editor.
- `PATCH /<public_id>/`, `DELETE /<public_id>/` — owner only.
- The response carries `media_warnings`: embedded generations whose own
  visibility is narrower than the artifact's, so viewers would see a broken
  image. The editor shows them.

### Generation

All generation goes through the existing `/v1` endpoints with the session, so
routing, capacity, metering and history work as they already do:

- HTML and the AI draft: `/v1/chat/completions`, streamed, thinking off
  (`chat_template_kwargs.enable_thinking=false`). The system prompts live in
  `frontend/utils/artifactPrompts.ts`. The draft is plain Markdown with
  directive lines (`::image …`, `::video …`, `::html …`) that the editor turns
  into blocks, then fills one by one.
- Images: `/v1/images/generations`.
- Video: `/v1/videos/generations` with `async: true`, polled at `/v1/jobs/<id>`.

### Safety

HTML blocks are untrusted code. They run in an `<iframe sandbox="allow-scripts
…">` from `srcdoc` **without** `allow-same-origin`, so the page gets an opaque
origin: no cookies, no session, no access to the app's DOM or API. It may load
libraries from public CDNs (the prompt points it at `esm.sh`/`unpkg`/`jsdelivr`)
and go full screen.

## Later

- Server-side generation (`/v1/artifacts`, MCP tool) so agents and ic.py can
  author artifacts too.
- Artifacts on the public profile and in collections; stars.
- Version history per HTML block; fork someone's artifact.
- Screenshot an HTML block for the share card.
