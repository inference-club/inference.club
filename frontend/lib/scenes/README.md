# Scenes

Small, looping three.js pieces that explain the club without words. They live
on the homepage today and are built to be reused anywhere.

```
lib/scenes/
  theme.ts        the palette and the colour of each kind of signal and role
  stage.ts        the stage: renderer, sizing, pausing, reduced motion, helpers
  diffusion.ts    the small model of image diffusion the scenes share
  scenes/
    signals.ts    every kind of signal, as six lanes crossing a line
    exchange.ts   people and agents ask; members' machines answer (3D, labelled)
    network.ts    one lit window, then a street, then a town
components/scenes/
  SceneStage.vue  the Vue frame a scene plays in
public/scenes/
  models/         a real generated 3D model as light meshes, and its picture
  speech-peaks.json   the waveform of a real spoken clip
```

Two other moving pieces on the homepage are not built on this stage:
`components/home/HomeLab.vue` (the bedroom, built with TresJS from the pieces
in `components/scene/`) and `components/home/DiffusionDemo.vue` (a 2D canvas
that uses `diffusion.ts`).

## Using a scene

```vue
<script setup lang="ts">
import SceneStage from '@/components/scenes/SceneStage.vue'
const load = () => import('@/lib/scenes/scenes/network')
</script>

<template>
  <SceneStage :load="load" label="Lights linking into a network" class="h-96 rounded-3xl border">
    <template #overlay>
      <p class="absolute left-4 top-4">Any HTML drawn over the canvas</p>
    </template>
  </SceneStage>
</template>
```

- **Size** comes from the class you give `SceneStage`; the scene fills it.
- **`label`** is read to people who cannot see the picture. Always write one.
- **`options`** are passed to the scene. Pass a constant or a `computed`: a new
  object rebuilds the scene.
- **`#overlay`** is for text. Keep words in HTML (sharp, selectable,
  translatable) and shapes in the scene.
- **`@state`** receives whatever the scene reports with `ctx.emit(name, value)`:
  the network's running count, or where the exchange scene's labels belong.

`SceneStage` does not load three.js or the scene until the panel is within
500px of the viewport. Scenes stop drawing when off screen, cap the pixel
ratio at 2 (1.5 on phones) and draw a single still frame when the person has
asked for reduced motion.

| Scene | Options | Reports |
| --- | --- | --- |
| `signals` | `art`: picture URLs; `mesh`, `wire`: mesh URLs; `peaks`: numbers 0..1 | |
| `exchange` | `callers` (count); `art`: picture URLs; `mesh`: mesh URL | `labels`: where each label goes (0..1 across and down); `kinds`: what each answer in flight is |
| `network` | `nodes` (count) | `count`: lights on |

## Writing a scene

A scene is one function. It gets a context, builds its objects, and returns
`update`:

```ts
import { sparks, type SceneFactory } from '../stage'

const fireflies: SceneFactory<{ count?: number }> = (ctx) => {
  const { THREE, palette, scene } = ctx
  const n = ctx.options?.count ?? 40
  const lights = sparks(ctx, n)                // n round lights, one draw call
  scene.add(lights.object)
  const amber = new THREE.Color(palette.amber)
  ctx.camera.position.set(0, 0, 8)

  return {
    poster: 2,                                 // the moment drawn for reduced motion
    update(t) {                                // t: seconds since the scene began
      for (let i = 0; i < n; i++) {
        lights.set(i, Math.sin(t + i) * 3, Math.cos(t * 0.7 + i * 2), 0, amber, 0.3, 0.8)
      }
      lights.commit()
    },
  }
}
export default fireflies
```

Rules that keep scenes cheap and consistent:

1. **Colour only from `ctx.palette`** (or `signalColor` / `roleColor`). Do not
   hard-code colours; the same scene must read at night and on paper. The
   exceptions are real things shown as themselves: generated pictures and the
   colours of a generated model.
2. **Everything with `dispose()` goes through `ctx.keep()`**: geometries,
   materials, textures.
3. **Loop, with no dead time.** Derive everything from `t`; do not accumulate
   state that drifts. Use `seeded()` at build time and `hash()` per frame
   instead of `Math.random()`, so the picture is the same on every visit.
   Something should be moving at every moment, including across the loop
   point.
4. **No text in the canvas.** Report numbers, or the places labels belong,
   with `ctx.emit` and let the page draw them. Values that change every frame
   should be written straight to the elements, not through Vue state.
5. **Stay light**: instanced meshes and point clouds, no shadows, no
   post-processing, no per-frame allocation.
6. **Fit any shape.** Handle `resize({ aspect })`; phones are tall. For flat
   pictures use `flatCamera(ctx, height)`.
7. **Ease everything.** Nothing should start or stop abruptly: use `smooth`,
   `easeInOut`, `easeOut`, or `easeBack` for things that pop into place.

### Helpers in `stage.ts`

| Helper | For |
| --- | --- |
| `sparks(ctx, n, { hard })` | A cloud of round lights with per-light position, colour, size (world units) and opacity: glows, nodes, trails. A trail is the same path drawn again a little earlier, smaller and fainter. |
| `loadMesh(THREE, url)` | Load a generated 3D model as a `BufferGeometry` with a colour per vertex (`.mesh`). |
| `ctx.glow(color, opacity)` | A flat material that adds light at night and inks on paper. |
| `flatCamera(ctx, height)` | An orthographic camera showing `height` world units. |
| `seeded(seed)`, `hash(n)` | Repeatable random numbers. |
| `ramp`, `smooth`, `clamp01`, `easeOut`, `easeInOut`, `easeBack` | Timing. |
| `softDot`, `sampleImage` | A round light texture for sprites; average colours of a picture on a grid. |

Point sizes are limited by the graphics driver (often to about 64–500 pixels),
so keep `sparks` for lights up to a few world units across and use a mesh for
anything bigger.

## The theme

At night the ground is a deep blue-black and everything that matters is a
bright, saturated light; lights add up where they cross. In the light theme
the same drawing is made in strong inks on warm white paper, without adding.
The generated artwork on the homepage is deliberately in every style going,
so the scenes carry the page's colour on their own.

| Kind of signal | Colour role |
| --- | --- |
| text | sky |
| image | amber |
| speech | teal |
| music | violet (running into pink) |
| video | coral |
| 3D shape | pink |

The picture lane is labelled "diffusion": it shows how the picture is made,
not only that there is one.

| Role | Drawn as |
| --- | --- |
| a person | a round ink dot |
| an agent | a lime diamond |
| a member's machine | an amber square |
| something private | a dashed violet ring |

Keep those meanings if you add a scene. In `signals`, the bright vertical line
is the machine: raw material on its left, the finished thing on its right.

## Real things in the scenes

- **Pictures** come from the showcase (`public/showcase/`).
- **A 3D model** made by the club's 3D service lives in `public/scenes/models/`
  as a light mesh (about 17,000 triangles from half a million) and a much
  coarser copy for wireframes, with the picture it was made from and an
  `index.json` of where it came from. `signals` shows it as a wireframe, as
  plain clay and with its normals or its own colours; `exchange` flies the
  coarse copy; the home lab stands it on a shelf. With no model, `signals`
  and `exchange` fall back to plain solids.
- **A voice**: `public/scenes/speech-peaks.json` is the loudness over time of
  the showcase's spoken clip, drawn by the speech lane.

All three are written by `scripts/showcase/scene_assets.py`.

## Checking a scene

Headless Chromium needs software WebGL to draw these:
`chromium.launch({ args: ['--use-gl=swiftshader', '--enable-unsafe-swiftshader'] })`.
It draws slowly, so scene time runs slower than the clock. Look at phone and
desktop widths, both themes, and with reduced motion on.
