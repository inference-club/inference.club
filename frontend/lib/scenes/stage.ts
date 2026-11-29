// The stage every scene runs on. It owns the things scenes should not have to
// think about: loading three.js on demand, the renderer and its size, pausing
// off screen, reduced motion, the palette, and cleaning up.
//
// A scene is a function. It receives a StageContext, adds objects to
// `ctx.scene`, and returns `update(t, dt)`. See README.md for a walkthrough.

import type * as T from 'three'
import { paletteFor, type Palette } from './theme'

export interface StageContext<O = unknown> {
  THREE: typeof T
  scene: T.Scene
  /** Replace with your own camera if you need a different projection. */
  camera: T.Camera
  renderer: T.WebGLRenderer
  palette: Palette
  dark: boolean
  /** Current canvas size in CSS pixels. */
  width: number
  height: number
  aspect: number
  /** True when the person asked for reduced motion: one still frame is drawn. */
  still: boolean
  /** Whatever the caller passed as scene options. */
  options: O
  /** Register anything with dispose() so the stage frees it on unmount. */
  keep<X extends { dispose(): void }>(x: X): X
  /** A material in a palette colour that glows on night and inks on paper. */
  glow(color: string, opacity?: number): T.MeshBasicMaterial
  /** Tell the page something (for example a counter to show beside the canvas). */
  emit(name: string, value: unknown): void
}

export interface SceneInstance {
  /** Called every frame while visible. `t` is seconds since the scene began. */
  update(t: number, dt: number): void
  /** Called when the canvas changes size (and once at start). */
  resize?(ctx: { width: number; height: number; aspect: number }): void
  dispose?(): void
  /** The moment to draw for reduced motion (seconds). Default 6. */
  poster?: number
}

export type SceneFactory<O = unknown> = (ctx: StageContext<O>) => SceneInstance | Promise<SceneInstance>

export interface MountOptions<O> {
  dark: boolean
  options: O
  onEmit?: (name: string, value: unknown) => void
  onReady?: () => void
}

/** Mount `factory` into `el`. Resolves to a function that tears it down. */
export async function mountStage<O>(
  el: HTMLElement,
  factory: SceneFactory<O>,
  opts: MountOptions<O>,
): Promise<() => void> {
  const THREE: typeof T = await import('three')
  const palette = paletteFor(opts.dark)
  // The canvas is opaque and painted with the palette's ground colour. Lights
  // are drawn additively, and additive blending on a transparent canvas also
  // adds alpha, which shows unlit (black) marks as dark smudges over the page.
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'low-power' })
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.setClearColor(palette.ground, 1)
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, el.clientWidth < 640 ? 1.5 : 2))
  renderer.domElement.style.cssText = 'display:block;width:100%;height:100%'
  el.appendChild(renderer.domElement)

  const trash: Array<{ dispose(): void }> = []
  const ctx: StageContext<O> = {
    THREE,
    scene: new THREE.Scene(),
    camera: new THREE.PerspectiveCamera(35, 1, 0.1, 200),
    renderer,
    palette,
    dark: opts.dark,
    width: el.clientWidth || 1,
    height: el.clientHeight || 1,
    aspect: (el.clientWidth || 1) / (el.clientHeight || 1),
    still: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    options: opts.options,
    keep: (x) => (trash.push(x), x),
    glow: (color, opacity = 1) => {
      const m = new THREE.MeshBasicMaterial({
        color,
        transparent: true,
        opacity,
        depthWrite: false,
        blending: palette.additive ? THREE.AdditiveBlending : THREE.NormalBlending,
      })
      trash.push(m)
      return m
    },
    emit: (name, value) => opts.onEmit?.(name, value),
  }

  let instance: SceneInstance
  let dead = false
  try {
    instance = await factory(ctx)
  } catch (e) {
    renderer.dispose()
    renderer.domElement.remove()
    throw e
  }

  const resize = () => {
    const w = el.clientWidth
    const h = el.clientHeight
    if (!w || !h) return
    ctx.width = w
    ctx.height = h
    ctx.aspect = w / h
    renderer.setSize(w, h, false)
    const cam = ctx.camera as T.PerspectiveCamera
    if (cam.isPerspectiveCamera) {
      cam.aspect = ctx.aspect
      cam.updateProjectionMatrix()
    }
    instance.resize?.(ctx)
  }

  const clock = new THREE.Clock()
  let visible = true
  let raf = 0
  let elapsed = 0
  const frame = () => {
    raf = 0
    if (dead || !visible) return
    const dt = Math.min(clock.getDelta(), 0.05)
    elapsed += dt
    instance.update(ctx.still ? instance.poster ?? 6 : elapsed, ctx.still ? 0 : dt)
    renderer.render(ctx.scene, ctx.camera)
    if (!ctx.still) raf = requestAnimationFrame(frame)
  }
  const kick = () => {
    if (!raf && visible && !dead) raf = requestAnimationFrame(frame)
  }

  const ro = new ResizeObserver(() => {
    resize()
    kick()
  })
  ro.observe(el)
  const io = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting
    if (visible) {
      clock.getDelta() // drop the time spent off screen
      kick()
    }
  }, { rootMargin: '80px' })
  io.observe(el)

  resize()
  kick()
  opts.onReady?.()

  return () => {
    dead = true
    cancelAnimationFrame(raf)
    ro.disconnect()
    io.disconnect()
    instance.dispose?.()
    trash.forEach((x) => x.dispose())
    renderer.dispose()
    renderer.domElement.remove()
  }
}

// ── Small helpers scenes share ─────────────────────────────────────────────

/** Deterministic random numbers, so a scene looks the same on every visit. */
export function seeded(seed: number): () => number {
  let s = seed >>> 0
  return () => {
    s = (s + 0x6d2b79f5) >>> 0
    let x = Math.imul(s ^ (s >>> 15), 1 | s)
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296
  }
}

export const clamp01 = (x: number) => Math.min(1, Math.max(0, x))
export const smooth = (x: number) => {
  const t = clamp01(x)
  return t * t * (3 - 2 * t)
}
/** 0→1 as `x` passes from `a` to `b`. */
export const ramp = (x: number, a: number, b: number) => clamp01((x - a) / (b - a))

/** Ease out: fast, then settling. */
export const easeOut = (x: number) => 1 - (1 - clamp01(x)) ** 3
/** Ease in and out, stronger than `smooth`. */
export const easeInOut = (x: number) => {
  const t = clamp01(x)
  return t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2
}
/** Ease out with a small overshoot: things that pop into place. */
export const easeBack = (x: number) => {
  const t = clamp01(x) - 1
  return 1 + 2.70158 * t * t * t + 1.70158 * t * t
}
/** A fixed pseudo-random number in 0..1 for `n` (the same on every frame). */
export const hash = (n: number) => {
  const x = Math.sin(n * 127.1 + 311.7) * 43758.5453
  return x - Math.floor(x)
}

/**
 * A cloud of round lights whose position, colour, size and opacity can each be
 * set every frame: sparks, trails, halos, nodes. One draw call. Sizes are in
 * world units and follow the camera (flat or perspective).
 *
 * `hard` is where the disc's edge starts to fade: 0 is a soft glow, 0.8 a
 * crisp dot.
 */
export interface Sparks {
  object: T.Points
  count: number
  set(i: number, x: number, y: number, z: number, color: T.Color, size: number, alpha?: number): void
  hide(i: number): void
  /** Call once per frame after the last `set`. */
  commit(): void
}
export function sparks(ctx: StageContext, count: number, opts: { hard?: number; depthTest?: boolean } = {}): Sparks {
  const { THREE } = ctx
  const pos = new Float32Array(count * 3)
  const col = new Float32Array(count * 3)
  const look = new Float32Array(count * 2) // size, alpha
  const geo = ctx.keep(new THREE.BufferGeometry())
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3))
  geo.setAttribute('look', new THREE.BufferAttribute(look, 2))
  const mat = ctx.keep(new THREE.ShaderMaterial({
    uniforms: { uScale: { value: 1 }, uPersp: { value: 0 }, uHard: { value: opts.hard ?? 0 } },
    vertexShader: `
      attribute vec3 color; attribute vec2 look;
      uniform float uScale, uPersp;
      varying vec3 vColor; varying float vAlpha;
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        gl_Position = projectionMatrix * mv;
        gl_PointSize = look.x * uScale * mix(1.0, 1.0 / max(0.001, -mv.z), uPersp);
        vColor = color; vAlpha = look.y;
      }`,
    fragmentShader: `
      uniform float uHard;
      varying vec3 vColor; varying float vAlpha;
      void main() {
        float d = length(gl_PointCoord - 0.5) * 2.0;
        float a = smoothstep(1.0, uHard, d);
        gl_FragColor = vec4(vColor, a * a * vAlpha);
        #include <colorspace_fragment>
      }`,
    transparent: true,
    depthWrite: false,
    depthTest: opts.depthTest ?? false,
    blending: ctx.palette.additive ? THREE.AdditiveBlending : THREE.NormalBlending,
  }))
  const object = new THREE.Points(geo, mat)
  object.frustumCulled = false
  const size = new THREE.Vector2()
  object.onBeforeRender = (renderer, _scene, camera) => {
    renderer.getDrawingBufferSize(size)
    const persp = camera as T.PerspectiveCamera
    const flat = camera as T.OrthographicCamera
    mat.uniforms.uPersp.value = persp.isPerspectiveCamera ? 1 : 0
    mat.uniforms.uScale.value = persp.isPerspectiveCamera
      ? size.y / (2 * Math.tan((persp.fov * Math.PI) / 360))
      : size.y / (flat.top - flat.bottom)
  }
  return {
    object,
    count,
    set(i, x, y, z, color, s, alpha = 1) {
      pos[i * 3] = x; pos[i * 3 + 1] = y; pos[i * 3 + 2] = z
      col[i * 3] = color.r; col[i * 3 + 1] = color.g; col[i * 3 + 2] = color.b
      look[i * 2] = s; look[i * 2 + 1] = alpha
    },
    hide(i) {
      look[i * 2 + 1] = 0
    },
    commit() {
      geo.attributes.position.needsUpdate = true
      geo.attributes.color.needsUpdate = true
      geo.attributes.look.needsUpdate = true
    },
  }
}

/**
 * A generated 3D model as a light mesh (see scripts/showcase/scene_assets.py).
 * Positions span -1..1 on the model's longest side, Y up; every vertex has
 * the colour of the model's own texture there. Null if it cannot be loaded.
 */
export async function loadMesh(THREE: typeof T, url: string): Promise<T.BufferGeometry | null> {
  try {
    const res = await fetch(url)
    if (!res.ok) return null
    const buf = await res.arrayBuffer()
    const view = new DataView(buf)
    if (view.getUint32(0, true) !== 0x534d4349) return null // "ICMS"
    const nv = view.getUint32(4, true)
    const nt = view.getUint32(8, true)
    const positions = new Float32Array(nv * 3)
    const colors = new Float32Array(nv * 3)
    for (let i = 0; i < nv * 3; i++) {
      positions[i] = view.getInt16(12 + i * 2, true) / 32767
      const c = view.getUint8(12 + nv * 6 + i) / 255
      colors[i] = c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
    }
    const at = 12 + nv * 9
    const wide = nv > 65535
    const index = wide ? new Uint32Array(nt * 3) : new Uint16Array(nt * 3)
    for (let i = 0; i < nt * 3; i++) index[i] = wide ? view.getUint32(at + i * 4, true) : view.getUint16(at + i * 2, true)
    const geo = new THREE.BufferGeometry()
    geo.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    geo.setAttribute('color', new THREE.BufferAttribute(colors, 3))
    geo.setIndex(new THREE.BufferAttribute(index, 1))
    geo.computeVertexNormals()
    return geo
  } catch {
    return null
  }
}

/** A soft round light as a texture, for points and sprites. */
export function softDot(THREE: typeof T, keep: StageContext['keep'], hard = false): T.Texture {
  const size = 64
  const cv = document.createElement('canvas')
  cv.width = cv.height = size
  const g = cv.getContext('2d')!
  const grad = g.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2)
  grad.addColorStop(0, 'rgba(255,255,255,1)')
  grad.addColorStop(hard ? 0.55 : 0.25, 'rgba(255,255,255,0.9)')
  grad.addColorStop(hard ? 0.7 : 0.6, hard ? 'rgba(255,255,255,0.15)' : 'rgba(255,255,255,0.25)')
  grad.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = grad
  g.fillRect(0, 0, size, size)
  return keep(new THREE.CanvasTexture(cv))
}

/** An orthographic camera that always shows `height` world units vertically. */
export function flatCamera(ctx: StageContext, height: number): T.OrthographicCamera {
  const cam = new ctx.THREE.OrthographicCamera(-1, 1, 1, -1, -50, 50)
  const fit = (aspect: number, h = height) => {
    cam.top = h / 2
    cam.bottom = -h / 2
    cam.left = (-h / 2) * aspect
    cam.right = (h / 2) * aspect
    cam.updateProjectionMatrix()
  }
  fit(ctx.aspect)
  cam.userData.fit = fit
  ctx.camera = cam
  return cam
}

/** Average colours of an image on a small grid (for mosaics). Null on failure. */
export function sampleImage(src: string, cols: number, rows: number): Promise<Uint8ClampedArray | null> {
  return new Promise((resolve) => {
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.onload = () => {
      try {
        const cv = document.createElement('canvas')
        cv.width = cols
        cv.height = rows
        const g = cv.getContext('2d')!
        // Centre-crop to the grid's shape.
        const want = cols / rows
        const have = img.width / img.height
        const sw = have > want ? img.height * want : img.width
        const sh = have > want ? img.height : img.width / want
        g.drawImage(img, (img.width - sw) / 2, (img.height - sh) / 2, sw, sh, 0, 0, cols, rows)
        resolve(g.getImageData(0, 0, cols, rows).data)
      } catch {
        resolve(null)
      }
    }
    img.onerror = () => resolve(null)
    img.src = src
  })
}
