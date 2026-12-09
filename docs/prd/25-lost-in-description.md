# PRD 25: Lost in Description

A small game with the club's models. Give it a picture. A vision model writes
down everything it sees, an image model paints a new picture from the words
alone, and the vision model judges how close it came. What survives the trip
from pixels to words and back is the fun part.

## The loop

1. **Describe.** The vision LLM (default: the club's Qwen 4, which reads
   images) looks at the image through seven lenses (subject, composition,
   light, color, medium, detail, mood) and ends with one dense prompt of
   120–200 words. The reply is Markdown with fixed headings, streamed so the
   page shows it looking. It is told to keep geometry (which way things face,
   where they sit, how much of the frame they fill) and not to name artists,
   real people or famous works, so the painter can't recall a picture by name.
2. **Paint.** The image model (default: FLUX 3 Klein) gets only that prompt,
   at the source's shape: about one megapixel, sides in steps of 16, between
   512 and 1536. This is text-to-image, not an edit: the painter never sees
   the original.
3. **Judge.** The vision LLM sees both images and returns
   `{score 0–100, kept[], lost[], verdict}`.

**Pass it on** makes the painting the next round's original, like the game of
telephone; the round page shows the chain with each round's score.

## Where it lives

- `/dashboard/reimagine`: drop, paste, upload or pick an image; choose the two
  models; browse your rounds.
- `/dashboard/reimagine/<id>`: what it saw, what it said, what it imagined,
  side by side or as a wipe, with the verdict and the chain.

## Data

`Reimagining` (migration 0055) stores one round: source image (URL, asset id,
size), describer, title, the full description and the prompt, painter, size,
seed, output image, score, judge notes, timings per stage, status, and
`parent` for chains. Owner-only CRUD at `/api/inference/reimaginings/`.

The page drives the model calls through `/v1` with the user's session (as the
Artifacts editor does) and saves after each stage, so a reload can finish a
round from where it stopped.

## Measured (local, 2026-12-08)

Describe about 20–30 s, paint about 18–20 s, judge about 5–9 s. Likeness scores
on six famous public-domain images ranged from about 40 to 65: the style and
subject usually survive, while exact faces, scale (Earthrise's tiny Earth) and
left/right orientation are what get lost.

## Later

- Share a round or a whole chain on a public page.
- Run several painters on the same words and compare.
- An "auto telephone" that passes a picture on N times by itself.
