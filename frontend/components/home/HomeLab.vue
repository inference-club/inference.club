<script setup lang="ts">
// The home lab: a bedroom full of machines, serving people and agents
// elsewhere, with friends' machines on the same network.
//
// On the left is the room: three RTX towers, a compact gold workstation, a
// gaming laptop and a second laptop, with posters on the walls (real pictures
// from the showcase, and the names of what runs here) and a generated 3D model
// standing on the shelf. In the middle is the club. On the right are two more
// households with a machine each, a person with a laptop, and an agent.
//
// What moves: a request (a capsule) travels from whoever asked, through the
// club, to a machine; that machine glows while it works; then the answer
// streams back the same way as a string of tokens, in the colour of what was
// asked for. Several of these overlap, and a friend's request is sometimes
// answered in this room, as this room's requests are sometimes answered there.
//
// Built with TresJS from the pieces in components/scene. Drag to turn it.
import { TresCanvas } from '@tresjs/core'
import { OrbitControls } from '@tresjs/cientos'
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import * as THREE from 'three'
import { useScenePalette } from '@/composables/useScenePalette'
import { loadMesh } from '@/lib/scenes/stage'
import { paletteFor, signalColor, type Signal } from '@/lib/scenes/theme'

const props = defineProps<{
  /** Real pictures for the posters, as URLs: [tall, tall, wide, wide]. */
  art: string[]
  /** A generated 3D model (mesh file) to stand on the shelf. */
  figurine?: string
}>()

const { t } = useI18n()
const { palette, isDark } = useScenePalette()
const HALF_PI = Math.PI / 2

// ── where things are (world units) ─────────────────────────────────────────
const ROOM: [number, number, number] = [-5.2, 0, 0.3]
const DESK: [number, number, number] = [2.0, 0, -2.55] // within the room
const at = (x: number, y: number, z: number) => new THREE.Vector3(ROOM[0] + x, y, ROOM[2] + z)

// Each machine: where a label sits, and where requests arrive.
const MACHINES = {
  towerA: { name: 'RTX 4090', anchor: at(DESK[0] + 1.85, 2.45, DESK[2] - 0.1) },
  towerB: { name: 'RTX 4090', anchor: at(-1.0, 1.45, -2.6) },
  towerC: { name: 'RTX 4090', anchor: at(-4.1, 1.45, 2.3) },
  spark: { name: 'DGX Spark', anchor: at(DESK[0] + 0.75, 1.5, DESK[2] + 0.2) },
  razer: { name: 'RTX 5090 laptop', anchor: at(DESK[0] - 1.65, 2.05, DESK[2] + 0.05) },
  laptop: { name: '', anchor: at(-4.05, 1.75, 0.6) }, // '' = the word for a laptop
  friend: { name: 'RTX 3090', anchor: new THREE.Vector3(9.4, 2.45, -1.1) },
  sofa: { name: '', anchor: new THREE.Vector3(9.6, 1.75, 3.7) },
} as const
type MachineKey = keyof typeof MACHINES

const SWITCH = at(0.3, 0.3, 1.5) // the room's own network: everything in it meets here
const HUB = new THREE.Vector3(3.2, 2.7, -2.9)
const TAILNET = new THREE.Vector3(-0.4, 0.12, 4.6)
const API = new THREE.Vector3(5.6, 0.12, 2.2)
const PERSON = new THREE.Vector3(3.2, 1.75, 6.5)
const AGENT = new THREE.Vector3(-1.0, 1.6, 7.3)

const viaRoom = (m: MachineKey) => [HUB, TAILNET, SWITCH, MACHINES[m].anchor]
const direct = (m: MachineKey) => [HUB, MACHINES[m].anchor]
const fromCaller = (c: THREE.Vector3) => [c, API, HUB]

// One request and its answer: who asks, which machine answers, and what for.
interface Route { ask: THREE.Vector3[]; answer: THREE.Vector3[]; machine: MachineKey; kind: Signal; start: number }
const ROUTES: Route[] = [
  { ask: fromCaller(PERSON), answer: viaRoom('towerA'), machine: 'towerA', kind: 'text', start: 0 },
  { ask: fromCaller(AGENT), answer: viaRoom('spark'), machine: 'spark', kind: 'music', start: 1.3 },
  { ask: fromCaller(AGENT), answer: direct('friend'), machine: 'friend', kind: 'image', start: 2.7 },
  { ask: fromCaller(PERSON), answer: viaRoom('razer'), machine: 'razer', kind: 'speech', start: 4.1 },
  // A friend's request answered in this room, and this room's answered at a friend's.
  { ask: [MACHINES.friend.anchor, HUB], answer: viaRoom('towerC'), machine: 'towerC', kind: 'video', start: 5.2 },
  { ask: [MACHINES.laptop.anchor, SWITCH, TAILNET, HUB], answer: direct('sofa'), machine: 'sofa', kind: 'text', start: 6.4 },
  { ask: fromCaller(AGENT), answer: viaRoom('towerB'), machine: 'towerB', kind: 'shape', start: 7.6 },
]

const ASK_TIME = 2.6
const THINK = 0.7
const TOKENS = 11
const TOKEN_GAP = 0.24
const TOKEN_FLIGHT = 2.6
const CYCLE = 9.2 // every route repeats on this period, offset by its start

// ── labels: HTML pinned to points in the scene ─────────────────────────────
interface Pin { key: string; pos: THREE.Vector3 }
const PINS: Pin[] = [
  { key: 'home', pos: at(-0.4, 4.9, -3.4) },
  { key: 'club', pos: new THREE.Vector3(3.2, 5.0, -4.2) },
  { key: 'tailnet', pos: new THREE.Vector3(TAILNET.x, 0.75, TAILNET.z) },
  { key: 'api', pos: new THREE.Vector3(API.x, 0.75, API.z) },
  { key: 'friendPlace', pos: new THREE.Vector3(9.3, 4.1, -2.2) },
  { key: 'sofaPlace', pos: new THREE.Vector3(9.7, 2.9, 3.2) },
  { key: 'person', pos: new THREE.Vector3(3.5, 3.0, 6.1) },
  { key: 'agent', pos: new THREE.Vector3(-1.0, 2.5, 7.3) },
  ...(Object.keys(MACHINES) as MachineKey[]).map((k) => ({ key: `m:${k}`, pos: MACHINES[k].anchor.clone().setY(MACHINES[k].anchor.y + 0.25) })),
]
const pinEls = new Map<string, HTMLElement>()
const setPin = (key: string, el: unknown) => {
  if (el) pinEls.set(key, el as HTMLElement)
  else pinEls.delete(key)
}

// ── runtime ────────────────────────────────────────────────────────────────
const root = ref<HTMLElement | null>(null)
const overlay = ref<HTMLElement | null>(null)
const cameraRef = shallowRef<THREE.PerspectiveCamera | null>(null)
const flows = new THREE.Group() // links, capsules, tokens, halos: built by hand
const figure = shallowRef<THREE.Object3D | null>(null)
const active = ref(false) // the canvas exists only while the panel is near the screen
const canTurn = ref(false) // dragging turns the scene, except on touch screens
const camPos = ref<[number, number, number]>([18.4, 13.6, 21])

let raf = 0
let io: IntersectionObserver | null = null
let ro: ResizeObserver | null = null
const trash: Array<{ dispose(): void }> = []
const keep = <X extends { dispose(): void }>(x: X) => (trash.push(x), x)

// A path that can be sampled by distance without making new objects.
interface Sampler { pts: THREE.Vector3[]; cum: number[]; total: number }
const sampler = (pts: THREE.Vector3[]): Sampler => {
  const cum = [0]
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + pts[i].distanceTo(pts[i - 1]))
  return { pts, cum, total: cum[cum.length - 1] }
}
const sample = (s: Sampler, u: number, out: THREE.Vector3, tangent?: THREE.Vector3) => {
  const d = Math.min(1, Math.max(0, u)) * s.total
  let i = 1
  while (i < s.pts.length - 1 && d > s.cum[i]) i++
  const seg = s.cum[i] - s.cum[i - 1]
  out.lerpVectors(s.pts[i - 1], s.pts[i], seg > 0 ? (d - s.cum[i - 1]) / seg : 0)
  tangent?.subVectors(s.pts[i], s.pts[i - 1]).normalize()
}

const build = () => {
  const P = paletteFor(isDark.value)
  const blending = isDark.value ? THREE.AdditiveBlending : THREE.NormalBlending

  // Links: one dashed line for each stretch any route uses, drawn once.
  const seen = new Set<string>()
  const id = (v: THREE.Vector3) => `${v.x.toFixed(2)},${v.y.toFixed(2)},${v.z.toFixed(2)}`
  const link = (a: THREE.Vector3, b: THREE.Vector3, color: string) => {
    const key = [id(a), id(b)].sort().join('|')
    if (seen.has(key)) return
    seen.add(key)
    const line = new THREE.Line(
      keep(new THREE.BufferGeometry().setFromPoints([a, b])),
      keep(new THREE.LineDashedMaterial({ color, dashSize: 0.2, gapSize: 0.16, transparent: true, opacity: 0.8 })),
    )
    line.computeLineDistances()
    flows.add(line)
  }
  ROUTES.forEach((r) => {
    // Cyan inside the tailnet (to machines), violet on the public API (from callers).
    for (let i = 1; i < r.ask.length; i++) link(r.ask[i - 1], r.ask[i], r.ask.includes(API) ? palette.value.linkApi : palette.value.linkTailscale)
    for (let i = 1; i < r.answer.length; i++) link(r.answer[i - 1], r.answer[i], palette.value.linkTailscale)
  })

  // A soft round glow, for halos over working machines.
  const cv = document.createElement('canvas')
  cv.width = cv.height = 64
  const g = cv.getContext('2d')!
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32)
  grad.addColorStop(0, 'rgba(255,255,255,1)')
  grad.addColorStop(0.4, 'rgba(255,255,255,0.35)')
  grad.addColorStop(1, 'rgba(255,255,255,0)')
  g.fillStyle = grad
  g.fillRect(0, 0, 64, 64)
  const glowTex = keep(new THREE.CanvasTexture(cv))

  const capsuleGeo = keep(new THREE.CapsuleGeometry(0.15, 0.4, 4, 12))
  const tokenGeo = keep(new THREE.SphereGeometry(0.13, 14, 10))
  const up = new THREE.Vector3(0, 1, 0)
  const pos = new THREE.Vector3()
  const dir = new THREE.Vector3()

  const runs = ROUTES.map((r) => {
    const colour = signalColor(P, r.kind)
    const capsule = new THREE.Mesh(capsuleGeo, keep(new THREE.MeshBasicMaterial({ color: colour, transparent: true, depthWrite: false })))
    const tokens = Array.from({ length: TOKENS }, () => new THREE.Mesh(tokenGeo, keep(new THREE.MeshBasicMaterial({ color: colour, transparent: true, depthWrite: false }))))
    const halo = new THREE.Sprite(keep(new THREE.SpriteMaterial({ map: glowTex, color: colour, transparent: true, depthWrite: false, opacity: 0, blending })))
    halo.position.copy(MACHINES[r.machine].anchor)
    flows.add(capsule, halo, ...tokens)
    // The whole way there, and the whole way back.
    const there = sampler([...r.ask, ...r.answer.slice(1)])
    const back = sampler([...there.pts].reverse())
    return { r, capsule, tokens, halo, there, back }
  })

  const fade = (u: number, slope: number) => Math.min(1, Math.min(u, 1 - u) * slope)
  const frame = (seconds: number) => {
    const busy = new Set<string>()
    for (const run of runs) {
      const time = (((seconds - run.r.start) % CYCLE) + CYCLE) % CYCLE
      // The request goes out…
      const asking = time < ASK_TIME
      run.capsule.visible = asking
      if (asking) {
        const u = time / ASK_TIME
        sample(run.there, u, pos, dir)
        run.capsule.position.copy(pos)
        run.capsule.quaternion.setFromUnitVectors(up, dir)
        run.capsule.material.opacity = 0.95 * fade(u, 9)
      }
      // …the machine works (and keeps glowing while it answers)…
      const working = time >= ASK_TIME - 0.15 && time < ASK_TIME + THINK + (TOKENS - 1) * TOKEN_GAP
      const pulse = working ? 0.75 + 0.25 * Math.sin(seconds * 9) : 0
      run.halo.material.opacity += ((working ? (isDark.value ? 0.85 : 0.5) * pulse : 0) - run.halo.material.opacity) * 0.2
      run.halo.scale.setScalar(2.2 + 0.6 * pulse)
      if (working) busy.add(`m:${run.r.machine}`)
      // …and the answer streams back, one token after another.
      run.tokens.forEach((tok, i) => {
        const u = (time - ASK_TIME - THINK - i * TOKEN_GAP) / TOKEN_FLIGHT
        tok.visible = u >= 0 && u <= 1
        if (!tok.visible) return
        sample(run.back, u, pos)
        tok.position.copy(pos)
        tok.material.opacity = 0.95 * fade(u, 7)
        tok.scale.setScalar(0.75 + 0.5 * Math.sin((i * 2.3) % Math.PI))
      })
    }
    // Light up the labels of machines that are working.
    pinEls.forEach((el, key) => { if (key.startsWith('m:')) el.dataset.busy = busy.has(key) ? '1' : '' })
  }
  return frame
}

const projected = new THREE.Vector3()
const placePins = () => {
  const cam = cameraRef.value
  const box = overlay.value
  if (!cam || !box) return
  const w = box.clientWidth
  const h = box.clientHeight
  cam.updateMatrixWorld()
  for (const pin of PINS) {
    const el = pinEls.get(pin.key)
    if (!el) continue
    projected.copy(pin.pos).project(cam)
    const x = (projected.x * 0.5 + 0.5) * w
    const y = (-projected.y * 0.5 + 0.5) * h
    el.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) translate(-50%, -50%)`
    el.style.opacity = projected.z > -1 && projected.z < 1 ? '1' : '0'
  }
}

onMounted(() => {
  canTurn.value = window.matchMedia('(pointer: fine)').matches && window.innerWidth >= 640
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  let frame: ((seconds: number) => void) | null = null
  let began = 0

  const tick = (now: number) => {
    if (!frame) frame = build()
    if (!began) began = now
    // Without motion, hold one busy moment.
    frame(still ? 4.4 : (now - began) / 1000)
    placePins()
    raf = requestAnimationFrame(tick)
  }
  // Colours are chosen when the moving parts are built, so a change of theme
  // rebuilds them.
  watch(isDark, () => {
    flows.clear()
    frame = null
  })
  // The scene is heavy: only keep it alive near the screen.
  io = new IntersectionObserver(([entry]) => {
    active.value = entry.isIntersecting
    cancelAnimationFrame(raf)
    if (active.value) raf = requestAnimationFrame(tick)
  }, { rootMargin: '300px 0px' })
  // Tall panels stand the camera further back so the whole scene still fits.
  const fit = () => {
    const el = root.value
    if (!el || !el.clientHeight) return
    const k = Math.max(1, 1.3 / (el.clientWidth / el.clientHeight))
    camPos.value = [18.4 * k, 13.6 * k, 21 * k]
  }
  ro = new ResizeObserver(fit)
  if (root.value) { io.observe(root.value); ro.observe(root.value); fit() }

  if (props.figurine) {
    loadMesh(THREE, props.figurine).then((geo) => {
      if (!geo) return
      keep(geo)
      figure.value = new THREE.Mesh(geo, keep(new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.85 })))
    })
  }
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  io?.disconnect()
  ro?.disconnect()
  trash.forEach((x) => x.dispose())
})
</script>

<template>
  <div ref="root" class="home-lab relative isolate overflow-hidden" role="img" :aria-label="t('landing.lab.label')" data-testid="home-lab">
    <ClientOnly>
      <TresCanvas v-if="active" :alpha="true" :clear-alpha="0" :class="canTurn ? '' : 'pointer-events-none'">
        <TresPerspectiveCamera ref="cameraRef" :position="camPos" :look-at="[2.1, 0.7, 1.3]" :fov="27" :near="0.1" :far="300" />
        <OrbitControls
          :target="[2.1, 0.7, 1.3]"
          :enable-damping="true"
          :damping-factor="0.08"
          :enable-pan="false"
          :enable-zoom="false"
          :enable-rotate="canTurn"
          :min-polar-angle="0.6"
          :max-polar-angle="1.35"
        />

        <TresAmbientLight :intensity="isDark ? 0.7 : 0.9" :color="isDark ? '#aab5d8' : '#ffffff'" />
        <TresDirectionalLight :position="[10, 14, 6]" :intensity="isDark ? 1.1 : 1.4" :color="isDark ? '#bcd0ff' : '#ffffff'" />
        <TresDirectionalLight :position="[-8, 6, -4]" :intensity="isDark ? 0.3 : 0.4" :color="isDark ? '#5a4cff' : '#ffe9c4'" />
        <!-- At night the room glows from its screens and cases. -->
        <TresPointLight :position="[-3.4, 2.2, -1.6]" :intensity="isDark ? 22 : 0" :distance="9" :decay="2" color="#22d3ee" />
        <TresPointLight :position="[-8.4, 1.8, 2.2]" :intensity="isDark ? 14 : 0" :distance="7" :decay="2" color="#f59e0b" />
        <TresPointLight :position="[3.2, 3.2, -3.4]" :intensity="isDark ? 20 : 0" :distance="10" :decay="2" color="#a855f7" />
        <TresPointLight :position="[9.2, 1.8, 0.6]" :intensity="isDark ? 12 : 0" :distance="8" :decay="2" color="#34d399" />

        <!-- ═══ The room ═══ -->
        <TresGroup :position="ROOM">
          <SceneFloorPad :size="[9.6, 6.7]" />
          <SceneWall :position="[0, 1.75, -3.28]" :size="[9.6, 3.8, 0.15]" :color="palette.bedroomWall" />
          <SceneWall :position="[-4.73, 1.75, 0]" :size="[0.15, 3.8, 6.7]" :color="palette.bedroomWall" />
          <SceneRug :position="[1.1, 0, 0.5]" :size="[5.4, 3.2]" />

          <!-- Bed, lamp, window -->
          <SceneBed :position="[-3.3, 0, -1.95]" />
          <SceneFloorLamp :position="[-1.9, 0, -2.85]" />
          <SceneWindow :position="[-4.64, 2.3, 2.3]" :rotation="[0, HALF_PI, 0]" />

          <!-- Back wall: a tall print over the bed, then what runs here. -->
          <SceneArtPoster :position="[-3.3, 2.55, -3.19]" :size="[1.05, 1.4]" :src="art[0]" />
          <SceneTextPoster
            :position="[-0.25, 2.75, -3.19]"
            :size="[0.95, 1.3]"
            variant="stack"
            :lines="['FLUX', 'NEMOTRON', 'ACE-STEP', 'LTX', 'TRELLIS', 'DIA']"
            bg="#111827"
            fg="#f8fafc"
            accent="#fbbf24"
          />
          <SceneArtPoster :position="[0.95, 2.6, -3.19]" :size="[0.95, 1.3]" :src="art[1]" />
          <SceneTextPoster :position="[2.3, 2.8, -3.19]" :size="[1.25, 0.85]" :lines="['k3s', 'home lab']" bg="#0b3b3a" fg="#ecfeff" accent="#5eead4" />
          <SceneArtPoster :position="[3.75, 2.6, -3.19]" :size="[1.35, 0.9]" :src="art[2]" />
          <!-- Side wall -->
          <SceneArtPoster :position="[-4.64, 2.55, -1.5]" :rotation="[0, HALF_PI, 0]" :size="[1.5, 0.95]" :src="art[3]" />
          <SceneTextPoster :position="[-4.64, 2.6, 0.35]" :rotation="[0, HALF_PI, 0]" :size="[1.2, 0.8]" :lines="['OPEN', 'WEIGHTS']" variant="stack" bg="#4c1d95" fg="#faf5ff" accent="#f0abfc" />

          <!-- The desk: gaming laptop, monitor, compact workstation, a tower -->
          <TresGroup :position="DESK">
            <SceneDesk :size="[4.8, 0.08, 1.25]" :height="1.0" />
            <SceneLaptop :position="[-1.65, 1.065, 0.05]" primary="RTX 5090" secondary="RAZER" fg="#44d62c" sub="#a3e635" body="#0b0f0c" glow="#44d62c" />
            <SceneMonitor :position="[-0.25, 1.04, -0.35]" primary="vLLM" secondary="MODEL LOADED" />
            <SceneMiniBox :position="[0.75, 1.04, 0.2]" />
            <ScenePcTower :position="[1.85, 1.615, -0.1]" rgb-color="#a855f7" accent-color="#22d3ee" />
            <SceneCoffeeMug :position="[0.1, 1.04, 0.42]" />
          </TresGroup>
          <SceneGamerChair :position="[1.7, 0.034, -1.0]" />
          <!-- A second tower on the floor between bed and desk -->
          <ScenePcTower :position="[-1.0, 0.575, -2.6]" rgb-color="#f472b6" accent-color="#38bdf8" />

          <!-- The shelf by the side wall: a laptop, a plant, a generated model -->
          <SceneDesk :position="[-4.05, 0, 0.6]" :size="[1.05, 0.06, 2.0]" :height="0.95" />
          <SceneLaptop :position="[-4.05, 0.99, 0.75]" :rotation="[0, HALF_PI, 0]" primary="k3s" secondary="NODE READY" />
          <ScenePlant :position="[-4.1, 0.98, -0.2]" />
          <primitive v-if="figure" :object="figure" :position="[-3.95, 1.38, 1.42]" :rotation="[0, HALF_PI * 0.7, 0]" :scale="[0.42, 0.42, 0.42]" />
          <!-- A third tower on the floor by the window -->
          <ScenePcTower :position="[-4.1, 0.575, 2.3]" :rotation="[0, HALF_PI, 0]" rgb-color="#f59e0b" accent-color="#f43f5e" />

          <!-- The room's switch: every machine here meets at this box. -->
          <TresMesh :position="[0.3, 0.1, 1.5]">
            <TresBoxGeometry :args="[0.9, 0.16, 0.5]" />
            <TresMeshStandardMaterial :color="palette.pc" :roughness="0.5" :metalness="0.3" />
          </TresMesh>
          <TresMesh v-for="i in 6" :key="i" :position="[0.3 - 0.33 + (i - 1) * 0.13, 0.13, 1.752]">
            <TresBoxGeometry :args="[0.06, 0.04, 0.01]" />
            <TresMeshBasicMaterial :color="i % 2 ? '#34d399' : '#22d3ee'" />
          </TresMesh>
        </TresGroup>

        <!-- ═══ The club ═══ -->
        <SceneCentralServer :position="[3.2, 1.6, -3.8]" />

        <!-- ═══ A friend's garage: one tower on a bench ═══ -->
        <TresGroup :position="[9.2, 0, -0.9]">
          <SceneFloorPad :size="[3.6, 3.2]" />
          <SceneWall :position="[0, 1.45, -1.55]" :size="[3.6, 3.2, 0.15]" />
          <SceneTextPoster :position="[-0.9, 2.2, -1.46]" :size="[0.9, 0.9]" :lines="['GPU', 'inside']" bg="#7c2d12" fg="#fff7ed" accent="#fdba74" />
          <SceneDesk :position="[0.2, 0, -0.7]" :size="[2.4, 0.08, 1.0]" :height="1.0" />
          <ScenePcTower :position="[0.2, 1.615, -0.75]" rgb-color="#34d399" accent-color="#a3e635" />
          <SceneMonitor :position="[-0.6, 1.04, -0.9]" primary="FLUX" secondary="GENERATING" sub="#f59e0b" />
          <SceneSimpleChair :position="[-0.4, 0, 0.5]" />
        </TresGroup>

        <!-- ═══ Someone's living room: a laptop on a low table ═══ -->
        <TresGroup :position="[9.6, 0, 3.7]">
          <SceneFloorPad :size="[2.8, 2.4]" />
          <SceneRug :position="[0, 0, 0]" :size="[2.2, 1.8]" />
          <SceneDesk :size="[1.6, 0.08, 1.0]" :height="0.7" />
          <SceneLaptop :position="[0, 0.76, 0]" primary="llama.cpp" secondary="SERVING" fg="#fbbf24" sub="#fde68a" glow="#f59e0b" />
          <ScenePlant :position="[0.95, 0, -0.75]" />
        </TresGroup>

        <!-- ═══ A person, anywhere ═══ -->
        <TresGroup :position="[3.4, 0, 6.5]">
          <SceneFloorPad :size="[3.0, 2.6]" />
          <SceneDesk :size="[2.2, 0.08, 1.1]" :height="1.0" leg-color="#1f2937" />
          <SceneLaptop :position="[-0.2, 1.06, 0]" primary="inference.club" secondary="STREAMING…" />
          <SceneCoffeeMug :position="[0.8, 1.04, 0.3]" />
          <SceneSimpleChair :position="[-0.2, 0, 1.0]" />
        </TresGroup>

        <!-- ═══ An agent ═══ -->
        <TresGroup :position="[-1.0, 0, 7.3]">
          <SceneFloorPad :size="[2.0, 1.9]" />
          <SceneRobot :position="[0, 0, 0]" :rotation="[0, 0.5, 0]" />
        </TresGroup>

        <!-- The two ways in: the private tailnet and the public API. -->
        <TresMesh :position="[TAILNET.x, 0.02, TAILNET.z]">
          <TresCylinderGeometry :args="[0.95, 0.95, 0.16, 40]" />
          <TresMeshStandardMaterial :color="palette.pillFill" :roughness="0.55" :emissive="isDark ? '#0e3a4a' : '#000000'" :emissive-intensity="isDark ? 0.6 : 0" />
        </TresMesh>
        <TresMesh :position="[API.x, 0.02, API.z]">
          <TresCylinderGeometry :args="[0.95, 0.95, 0.16, 40]" />
          <TresMeshStandardMaterial :color="palette.pillFill" :roughness="0.55" :emissive="isDark ? '#3a1758' : '#000000'" :emissive-intensity="isDark ? 0.6 : 0" />
        </TresMesh>

        <primitive :object="flows" />
      </TresCanvas>

      <!-- Labels, pinned to points in the scene and moved every frame. -->
      <div ref="overlay" class="pointer-events-none absolute inset-0 select-none">
        <div :ref="(el) => setPin('home', el)" class="pin text-center">
          <p class="text-[11px] font-bold uppercase tracking-widest sm:text-xs">{{ t('landing.lab.home') }}</p>
          <p class="text-[10px] uppercase tracking-wider opacity-60">{{ t('landing.lab.homeSub') }}</p>
        </div>
        <div :ref="(el) => setPin('club', el)" class="pin text-center">
          <p class="text-lg font-bold tracking-tight sm:text-2xl">inference.club</p>
          <p class="text-[10px] font-semibold uppercase tracking-widest text-indigo-500 dark:text-indigo-300">{{ t('landing.lab.clubSub') }}</p>
        </div>
        <div :ref="(el) => setPin('tailnet', el)" class="pin hidden sm:block">
          <p class="chip border-cyan-500/40 text-cyan-700 dark:text-cyan-200">tailnet</p>
        </div>
        <div :ref="(el) => setPin('api', el)" class="pin hidden sm:block">
          <p class="chip border-fuchsia-500/40 font-mono text-fuchsia-700 dark:text-fuchsia-200">api.inference.club/v1</p>
        </div>
        <div v-for="k in ['friendPlace', 'sofaPlace', 'person', 'agent']" :key="k" :ref="(el) => setPin(k, el)" class="pin hidden sm:block">
          <p class="text-[10px] font-bold uppercase tracking-widest opacity-80 sm:text-[11px]">{{ t(`landing.lab.${k}`) }}</p>
        </div>
        <!-- One small tag per machine; it lights while that machine works. -->
        <div v-for="(m, k) in MACHINES" :key="k" :ref="(el) => setPin(`m:${k}`, el)" class="pin machine hidden sm:block">
          <p class="chip font-mono">{{ m.name || t('landing.lab.laptop') }}</p>
        </div>
        <p v-if="canTurn" class="absolute bottom-3 left-1/2 -translate-x-1/2 font-mono text-[10px] tracking-wider opacity-50">{{ t('landing.lab.hint') }}</p>
      </div>
    </ClientOnly>
  </div>
</template>

<style scoped>
.home-lab {
  background:
    radial-gradient(90% 70% at 20% 40%, color-mix(in oklab, #22d3ee 9%, transparent), transparent 70%),
    radial-gradient(80% 70% at 85% 60%, color-mix(in oklab, #a855f7 10%, transparent), transparent 70%),
    var(--card);
}
.pin {
  position: absolute;
  left: 0;
  top: 0;
  opacity: 0;
  white-space: nowrap;
  will-change: transform;
}
.chip {
  border-radius: 9999px;
  border-width: 1px;
  padding: 0.15rem 0.6rem;
  font-size: 11px;
  background: color-mix(in oklab, var(--background) 88%, transparent);
  transition: background-color 0.25s, color 0.25s, border-color 0.25s, box-shadow 0.25s;
}
.machine[data-busy='1'] .chip {
  border-color: #f59e0b;
  color: #b45309;
  box-shadow: 0 0 0 3px rgb(245 158 11 / 0.25);
}
:global(.dark) .machine[data-busy='1'] .chip {
  color: #fde68a;
}
</style>
