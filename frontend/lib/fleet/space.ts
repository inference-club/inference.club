// The 3D view of the machines: one floor, everything standing on it, no cards.
// Plain three.js on purpose. It is rebuilt piece by piece when the data changes,
// so a refresh every few seconds never restarts a video or reloads a model.
import * as THREE from 'three'
import { MapControls } from 'three/examples/jsm/controls/MapControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { block, buildMachine, dispose } from '@/lib/fleet/models3d'
import { OTHER_COLOR, describeService, gb, machineName, type Creation, type FleetMachine, type FleetService } from '@/composables/useFleet'
import type { stationFacts } from '@/composables/useStation'
import { radialGlowTexture } from '@/utils/glow'

type Item = Creation & { service: FleetService }
type Facts = ReturnType<typeof stationFacts>
export interface Station { key: string; m: FleetMachine; facts: Facts }

export type Hit =
  | { kind: 'machine'; station: Station; tip: string }
  | { kind: 'service'; station: Station; to: unknown; name: string; tip: string }
  | { kind: 'parked'; station: Station; service: FleetService; tip: string }
  | { kind: 'layer'; station: Station; name: string; tip: string }
  | { kind: 'screen'; station: Station; item: Item; tip: string }

export interface SpaceOptions {
  t: (key: string, args?: Record<string, unknown>) => string
  still: (url: string) => string
  calm: boolean
  onHover: (hit: Hit | null) => void
  onPick: (hit: Hit) => void
  onView: (percent: number) => void
  /** A clip started: everything else on the page should go quiet. */
  onSound: () => void
  /** A clip can't play inside the scene. */
  onStuck: (item: Item) => void
}

const CELL = 19.6 // station width plus the gap to the next one
const GAP = 6.5 // a tower in front must not hide the row behind it
const LEFT = -6.5
const GB = 0.11 // height of one gigabyte, the same for every machine
const ISO = new THREE.Vector3(1, Math.sqrt(2) * Math.tan(Math.PI / 6), 1).normalize()
const LOOK = {
  dark: { floor: '#0b0d13', grid: 'rgba(138,150,178,.2)', text: '#f3f5fa', soft: '#97a1b6', glass: '#cfe0ff', shadow: 0.5, sky: 0.55, sun: 2.1 },
  light: { floor: '#e4e7ed', grid: 'rgba(80,92,120,.2)', text: '#171a22', soft: '#5d667a', glass: '#7f93b8', shadow: 0.2, sky: 0.95, sun: 2.2 },
}
const kindOf = (c: Creation) =>
  c.video_url ? 'video' : c.model_url ? 'model' : c.image_url ? 'image' : c.audio_url ? 'audio' : 'text'

export function createSpace(host: HTMLElement, o: SpaceOptions) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.toneMapping = THREE.NeutralToneMapping
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFShadowMap
  renderer.shadowMap.autoUpdate = false
  const canvas = renderer.domElement
  canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;outline:none'
  host.appendChild(canvas)

  const scene = new THREE.Scene()
  const pmrem = new THREE.PMREMGenerator(renderer)
  const room = new RoomEnvironment()
  const env = pmrem.fromScene(room, 0.04)
  scene.environment = env.texture
  dispose(room)
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 900)
  const controls = new MapControls(camera, canvas)
  Object.assign(controls, {
    enableDamping: !o.calm, dampingFactor: 0.12, zoomToCursor: true, minPolarAngle: 0.12, maxPolarAngle: 1.36, screenSpacePanning: false,
    zoomSpeed: 1.4,
  })

  const sun = new THREE.DirectionalLight('#ffffff', 2)
  sun.castShadow = true
  sun.shadow.mapSize.set(4096, 4096)
  sun.shadow.bias = -0.0006
  sun.shadow.normalBias = 0.05
  sun.shadow.radius = 3
  scene.add(sun, sun.target)
  const world = new THREE.Group()
  scene.add(world)

  let dark = true
  let look = LOOK.dark
  let font = 'system-ui, sans-serif'
  let behind = false // looking from the back: words turn around to stay readable
  let dirty = true // draw at least one more frame

  // ---- pictures -------------------------------------------------------------
  const cache = new Map<string, Promise<HTMLImageElement>>()
  const picture = (url: string): Promise<HTMLImageElement> => {
    const load = (cors: string) => new Promise<HTMLImageElement>((ok, no) => {
      const img = new Image()
      img.crossOrigin = cors
      img.onload = () => ok(img)
      img.onerror = no
      img.src = url
    })
    let p = cache.get(url)
    if (!p) {
      // Private results need the session; public buckets refuse to see one.
      p = load('use-credentials').catch(() => load('anonymous'))
      p.catch(() => cache.delete(url))
      cache.set(url, p)
    }
    return p
  }
  const paper = (w: number, h: number) => {
    const c = document.createElement('canvas')
    c.width = Math.ceil(w)
    c.height = Math.ceil(h)
    const map = new THREE.CanvasTexture(c)
    map.colorSpace = THREE.SRGBColorSpace
    map.anisotropy = renderer.capabilities.getMaxAnisotropy()
    return { c, x: c.getContext('2d')!, map }
  }

  // ---- things that stand on the floor ---------------------------------------
  /** Words painted on the floor, starting at (x, z) and running along x. */
  interface Words { text: string; size: number; color: string; weight?: number; dot?: string }
  function paint(lines: Words[], x: number, z: number, max: number): THREE.Mesh {
    const K = 72
    const probe = paper(4, 4)
    const measured = lines.map((l) => {
      const set = (s: string) => { probe.x.font = `${l.weight ?? 600} ${l.size * K}px ${font}`; return probe.x.measureText(s).width / K }
      const lead = l.dot ? l.size * 0.62 : 0
      let text = l.text
      if (set(text) + lead > max) {
        while (text.length > 1 && set(`${text}…`) + lead > max) text = text.slice(0, -1)
        text = `${text.trimEnd()}…`
      }
      return { ...l, text, lead, w: set(text) + lead }
    })
    probe.map.dispose()
    const w = Math.max(...measured.map(l => l.w)) + 0.2
    const h = measured.reduce((n, l) => n + l.size * 1.24, 0)
    const p = paper(w * K, h * K)
    p.x.textBaseline = 'middle'
    let y = 0
    for (const l of measured) {
      const mid = (y + l.size * 0.62) * K
      if (l.dot) {
        p.x.fillStyle = l.dot
        p.x.beginPath()
        p.x.arc(l.size * 0.24 * K, mid, l.size * 0.19 * K, 0, 7)
        p.x.fill()
      }
      p.x.font = `${l.weight ?? 600} ${l.size * K}px ${font}`
      p.x.fillStyle = l.color
      p.x.fillText(l.text, l.lead * K, mid)
      y += l.size * 1.24
    }
    const mesh = new THREE.Mesh(
      new THREE.PlaneGeometry(w, h),
      new THREE.MeshBasicMaterial({ map: p.map, transparent: true, depthWrite: false, toneMapped: false }))
    mesh.rotation.x = -Math.PI / 2
    mesh.position.set(x + w / 2, 0.03, z + h / 2)
    mesh.renderOrder = 2
    mesh.rotation.z = behind ? Math.PI : 0
    mesh.userData.words = true
    return mesh
  }

  /** A white cube with the maker's mark on every side you can see. */
  function cube(size: number, logo: string | null, name: string, solid: boolean): THREE.Group {
    const g = new THREE.Group()
    const mat = new THREE.MeshStandardMaterial({ color: solid ? '#f7f8fb' : dark ? '#8b93a5' : '#b9c0cf', roughness: 0.35 })
    g.add(block(size, solid ? size : 0.3, size, mat, [0, (solid ? size : 0.3) / 2, 0], solid ? size * 0.15 : 0.12))
    const p = paper(256, 256)
    const mark = new THREE.MeshBasicMaterial({ map: p.map, transparent: true, depthWrite: false, toneMapped: false, opacity: solid ? 1 : 0.85 })
    const letter = () => {
      p.x.fillStyle = '#475069'
      p.x.font = `700 170px ${font}`
      p.x.textAlign = 'center'
      p.x.textBaseline = 'middle'
      p.x.fillText(name.slice(0, 1).toUpperCase(), 128, 138)
      p.map.needsUpdate = true
      dirty = true
    }
    if (logo) {
      picture(logo).then((img) => {
        const [iw, ih] = [img.naturalWidth || 256, img.naturalHeight || 256]
        const k = Math.min(256 / iw, 256 / ih)
        p.x.drawImage(img, (256 - iw * k) / 2, (256 - ih * k) / 2, iw * k, ih * k)
        p.map.needsUpdate = true
        dirty = true
      }).catch(letter)
    }
    else letter()
    const s = size * 0.62
    const geo = new THREE.PlaneGeometry(s, s)
    const half = size / 2 + 0.012
    const put = (x: number, y: number, z: number, rx: number, ry: number) => {
      const m = new THREE.Mesh(geo, mark)
      m.position.set(x, y, z)
      m.rotation.set(rx, ry, 0)
      m.renderOrder = 3
      g.add(m)
    }
    put(0, (solid ? size : 0.3) + 0.012, 0, -Math.PI / 2, 0)
    if (solid) {
      put(0, size / 2, half, 0, 0)
      put(half, size / 2, 0, 0, Math.PI / 2)
      put(0, size / 2, -half, 0, Math.PI)
      put(-half, size / 2, 0, 0, -Math.PI / 2)
    }
    return g
  }

  function memory(st: Station): THREE.Group {
    const g = new THREE.Group()
    const total = st.m.memory.total_gb
    if (!total) return g
    const h = Math.max(total * GB, 0.9)
    const S = 2.4
    let y = 0.12
    const top = h + 0.12
    for (const l of st.m.online ? [...st.facts.layers].sort((a, b) => b.gb - a.gb) : []) {
      const d = Math.min(Math.max(l.gb * GB, 0.06), top - y)
      if (d <= 0.01) break
      const b = block(S - 0.24, Math.max(d - 0.03, 0.02), S - 0.24, new THREE.MeshStandardMaterial({
        color: l.color, emissive: l.color, emissiveIntensity: dark ? 0.3 : 0.1, roughness: 0.5, envMapIntensity: 0.4,
      }), [0, y + d / 2, 0])
      b.userData.hit = { kind: 'layer', station: st, name: l.key, tip: l.label } satisfies Hit
      b.userData.layer = l.key
      g.add(b)
      y += d
    }
    const glass = new THREE.Mesh(new THREE.BoxGeometry(S, h, S), new THREE.MeshStandardMaterial({
      color: look.glass, transparent: true, opacity: dark ? 0.09 : 0.16, roughness: 0.05, depthWrite: false,
    }))
    glass.position.y = 0.12 + h / 2
    glass.renderOrder = 4
    const edge = new THREE.LineSegments(new THREE.EdgesGeometry(glass.geometry),
      new THREE.LineBasicMaterial({ color: look.glass, transparent: true, opacity: 0.6 }))
    edge.position.copy(glass.position)
    g.add(glass, edge, block(S + 0.3, 0.12, S + 0.3, new THREE.MeshStandardMaterial({ color: '#2a2f3b' }), [0, 0.06, 0]))
    return g
  }

  // ---- monitors: the last thing a machine made ------------------------------
  interface Show { station: string; item: Item; toggle: () => void; stop: () => void; tick?: (s: number) => void }
  const shows = new Map<string, Show>()
  const spinning = new Map<string, THREE.Object3D>()

  function monitor(st: Station, item: Item): THREE.Group {
    const g = new THREE.Group()
    const [W, H] = [7.4, 4.1625]
    const shell = new THREE.MeshStandardMaterial({ color: '#1b1e27', roughness: 0.4, metalness: 0.4 })
    g.add(
      block(W + 0.44, H + 0.44, 0.26, shell, [0, 3.7, 0], 0.12),
      block(0.7, 1.7, 0.2, shell, [0, 0.95, -0.12]),
      block(3, 0.14, 1.7, shell, [0, 0.07, -0.1], 0.06),
    )
    const p = paper(1024, 576)
    const face = new THREE.MeshBasicMaterial({ map: p.map, toneMapped: false })
    const glass = new THREE.Mesh(new THREE.PlaneGeometry(W, H), face)
    glass.position.set(0, 3.7, 0.137)
    g.add(glass)

    const kind = kindOf(item)
    const { color } = describeService(item.service)
    const source = kind === 'video' ? item.video_url : item.image_url || item.cover_url
    let img: HTMLImageElement | null = null
    let playing = false
    let bars: number[] = []
    if (kind === 'audio') {
      let n = 7
      for (const ch of item.id) n = (n * 31 + ch.charCodeAt(0)) >>> 0
      bars = Array.from({ length: 30 }, () => { n = (n * 1103515245 + 12345) >>> 0; return 0.18 + ((n >> 16) % 72) / 100 })
    }
    const draw = (time = 0) => {
      const { x } = p
      const wash = x.createLinearGradient(0, 0, 1024, 576)
      wash.addColorStop(0, color)
      wash.addColorStop(0.85, '#12141b')
      x.fillStyle = kind === 'text' ? '#10131b' : wash
      x.fillRect(0, 0, 1024, 576)
      if (img) {
        const k = Math.max(1024 / img.naturalWidth, 576 / img.naturalHeight)
        x.globalAlpha = kind === 'audio' ? 0.6 : 1
        x.drawImage(img, (1024 - img.naturalWidth * k) / 2, (576 - img.naturalHeight * k) / 2, img.naturalWidth * k, img.naturalHeight * k)
        x.globalAlpha = 1
      }
      x.fillStyle = 'rgba(255,255,255,.9)'
      for (const [i, b] of bars.entries()) {
        const h = 190 * b * (playing ? 0.55 + 0.45 * Math.sin(time * 9 + i * 1.7) : 1)
        x.fillRect(72 + i * 30, 520 - h, 17, h)
      }
      if (kind === 'text') {
        x.fillStyle = 'rgba(255,255,255,.1)'
        x.beginPath()
        x.roundRect(60, 70, 904, 436, 40)
        x.fill()
        x.fillStyle = '#eef1f8'
        x.font = `500 46px ${font}`
        x.textBaseline = 'top'
        let line = ''
        let row = 0
        // Break on spaces, or anywhere in scripts that don't use them.
        for (const word of (item.text || item.title || o.t('fleet.screen.untitled')).slice(0, 400).match(/[^\s\u3000-\u9fff\uac00-\ud7af]+\s*|./gsu) ?? []) {
          if (line && x.measureText(line + word).width > 810) {
            if (row === 5) { line = `${line.trimEnd()}…`; break }
            x.fillText(line, 106, 112 + row++ * 60)
            line = ''
          }
          line += word.replace(/\s+/g, ' ')
        }
        x.fillText(line, 106, 112 + row * 60)
      }
      if ((kind === 'video' || kind === 'audio') && !playing) {
        const cy = kind === 'audio' ? 210 : 288
        x.fillStyle = 'rgba(255,255,255,.95)'
        x.beginPath()
        x.arc(512, cy, 74, 0, 7)
        x.fill()
        x.fillStyle = '#0b0d12'
        x.beginPath()
        x.moveTo(490, cy - 36)
        x.lineTo(490, cy + 36)
        x.lineTo(552, cy)
        x.fill()
      }
      p.map.needsUpdate = true
      dirty = true
    }
    draw()
    if (source) picture(o.still(source)).then((i) => { img = i; draw() }).catch(() => {})

    if (kind === 'video' || kind === 'audio') {
      let media: HTMLVideoElement | HTMLAudioElement | null = null
      let film: THREE.VideoTexture | null = null
      const show = () => {
        face.map = playing && film ? film : p.map
        face.needsUpdate = true
        draw()
      }
      const stop = () => { media?.pause() }
      const toggle = () => {
        if (media && !media.paused) return stop()
        if (!media) {
          const m = document.createElement(kind)
          media = m
          m.crossOrigin = ['PRIVATE', 'SECRET'].includes(item.visibility) ? 'use-credentials' : 'anonymous'
          m.onplay = () => { playing = true; if (!film) show() }
          m.onpause = m.onended = () => { playing = false; show() }
          m.onerror = () => { playing = false; media = null; show(); o.onStuck(item) }
          if (m instanceof HTMLVideoElement) {
            m.playsInline = true
            m.loop = true
            m.onplaying = () => {
              if (!film) {
                film = new THREE.VideoTexture(m)
                film.colorSpace = THREE.SRGBColorSpace
                // Fill the screen without stretching.
                const a = m.videoWidth / m.videoHeight / (W / H)
                film.repeat.set(Math.min(1, 1 / a), Math.min(1, a))
                film.offset.set((1 - film.repeat.x) / 2, (1 - film.repeat.y) / 2)
              }
              playing = true
              show()
            }
          }
          m.src = (kind === 'video' ? item.video_url : item.audio_url)!
        }
        for (const s of shows.values()) if (s.station !== st.key) s.stop()
        o.onSound()
        media.play().catch(() => {})
      }
      shows.set(st.key, {
        station: st.key, item, toggle, stop,
        tick: (s) => { if (playing) { dirty = true; if (kind === 'audio') draw(s) } },
      })
      g.userData.free = () => {
        shows.delete(st.key)
        if (media) { media.onerror = media.onpause = null; media.pause(); media.removeAttribute('src'); media.load() }
        film?.dispose()
        p.map.dispose()
      }
    }
    return g
  }

  /** A 3D model it made, turning on a stand. A monitor holds the place until it loads. */
  function stand(st: Station, item: Item): THREE.Group {
    const g = new THREE.Group()
    const screen = monitor(st, item)
    g.add(screen)
    let gone = false
    g.userData.free = () => { gone = true; spinning.delete(st.key) }
    void (async () => {
      const { GLTFLoader } = await import('three/examples/jsm/loaders/GLTFLoader.js')
      const get = (cred: boolean) => new GLTFLoader().setWithCredentials(cred).loadAsync(item.model_url!)
      const gltf = await get(false).catch(() => get(true)).catch(() => null)
      if (!gltf) return
      if (gone) return dispose(gltf.scene)
      const box = new THREE.Box3().setFromObject(gltf.scene)
      const size = box.getSize(new THREE.Vector3())
      const mid = box.getCenter(new THREE.Vector3())
      const inner = new THREE.Group()
      inner.position.set(-mid.x, -box.min.y, -mid.z)
      inner.add(gltf.scene)
      gltf.scene.traverse((n) => { n.castShadow = true; n.receiveShadow = true })
      const turn = new THREE.Group()
      turn.scale.setScalar(Math.min(5 / size.y, 4.4 / Math.hypot(size.x, size.z)))
      turn.position.y = 0.9
      turn.add(inner)
      const { color } = describeService(item.service)
      const post = new THREE.Mesh(new THREE.CylinderGeometry(2.5, 2.7, 0.8, 64), new THREE.MeshStandardMaterial({ color: '#232733', roughness: 0.35, metalness: 0.4 }))
      post.position.y = 0.4
      post.castShadow = post.receiveShadow = true
      const ring = new THREE.Mesh(new THREE.TorusGeometry(2.45, 0.07, 10, 80), new THREE.MeshStandardMaterial({ color: '#000', emissive: color, emissiveIntensity: 1.8 }))
      ring.rotation.x = Math.PI / 2
      ring.position.y = 0.81
      g.remove(screen)
      dispose(screen)
      g.add(post, ring, turn)
      spinning.set(st.key, turn)
      renderer.shadowMap.needsUpdate = true
      dirty = true
    })()
    return g
  }

  // ---- stations -------------------------------------------------------------
  interface Part { key: string; group: THREE.Group; fans?: THREE.Object3D[]; lifts: THREE.Object3D[] }
  interface Placed { root: THREE.Group; parts: Map<string, Part>; depth: number }
  const placed = new Map<string, Placed>()
  let order: Station[] = []

  const clear = (part: Part) => {
    part.group.traverse(n => n.userData.free?.())
    dispose(part.group, keep)
    part.group.removeFromParent()
  }
  function part(pl: Placed, name: string, key: string, make: (g: THREE.Group) => unknown) {
    const full = `${dark}|${key}`
    const old = pl.parts.get(name)
    if (old?.key === full) return
    if (old) clear(old)
    const group = new THREE.Group()
    const made = make(group)
    const fans = Array.isArray(made) ? made as THREE.Object3D[] : undefined
    pl.root.add(group)
    const lifts: THREE.Object3D[] = []
    group.traverse((n) => { if (n.userData.lift !== undefined) lifts.push(n) })
    pl.parts.set(name, { key: full, group, fans, lifts })
    renderer.shadowMap.needsUpdate = true
  }
  const tag = (g: THREE.Object3D, hit: Hit) => { g.userData.hit = hit; return g }
  /** An unseen box around a small thing, so it's easy to hit. */
  const target = (w: number, h: number, d: number, x: number, z: number) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), new THREE.MeshBasicMaterial({ visible: false }))
    m.position.set(x, h / 2, z)
    return m
  }

  function furnish(pl: Placed, st: Station) {
    const { m, facts: f } = st
    const { t } = o
    const name = machineName(m)
    const me: Hit = { kind: 'machine', station: st, tip: `${name} · ${f.subtitle}` }
    part(pl, 'machine', JSON.stringify([f.look, m.online]), (g) => {
      tag(g, me)
      if (m.online) {
        const pool = new THREE.Mesh(new THREE.PlaneGeometry(17, 17), new THREE.MeshBasicMaterial({
          map: glowMap, color: f.look.glow || '#7f9cff', transparent: true, opacity: dark ? 0.3 : 0.12, depthWrite: false, toneMapped: false,
        }))
        pool.rotation.x = -Math.PI / 2
        pool.position.y = 0.01
        pool.renderOrder = 1
        pool.raycast = () => {}
        g.add(pool)
      }
      if (f.look.model === 'picture' && f.look.picture_url) {
        const mat = new THREE.MeshBasicMaterial({ transparent: true, alphaTest: 0.05, side: THREE.DoubleSide, toneMapped: false, visible: false })
        const pic = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), mat)
        pic.rotation.y = Math.PI / 4
        pic.castShadow = true
        g.add(pic)
        picture(f.look.picture_url).then((img) => {
          const p = paper(img.naturalWidth, img.naturalHeight)
          if (!m.online) p.x.filter = 'grayscale(1) brightness(.6)'
          p.x.drawImage(img, 0, 0)
          const k = Math.min(7.5 / img.naturalWidth, 7.5 / img.naturalHeight)
          pic.scale.set(img.naturalWidth * k, img.naturalHeight * k, 1)
          pic.position.y = (img.naturalHeight * k) / 2
          mat.map = p.map
          mat.visible = true
          mat.needsUpdate = true
          renderer.shadowMap.needsUpdate = true
          dirty = true
        }).catch(() => {})
        return
      }
      const built = buildMachine(f.look, m.online)
      g.add(built.group)
      return built.fans
    })
    part(pl, 'memory', JSON.stringify([m.online, m.memory.total_gb, f.layers.map(l => [l.key, gb(l.gb)])]), (g) => {
      const tank = memory(st)
      tank.position.set(-5.2, 0, 2)
      g.add(tank)
    })
    const free = m.online && m.memory.free_gb !== null
      ? `${gb(m.memory.free_gb)} GB ${t('fleet.freeOf', { total: gb(m.memory.total_gb) })}` : m.online ? '' : t('fleet.off')
    part(pl, 'name', JSON.stringify([name, f.subtitle, free, m.online]), (g) => {
      tag(g, me)
      const words: Words[] = [
        { text: name, size: 2.5, weight: 800, color: look.text, dot: m.online ? '#34d399' : '#6b7280' },
        { text: f.subtitle, size: 0.9, weight: 500, color: look.soft },
      ]
      if (free) words.push({ text: free, size: 0.95, weight: 700, color: m.online ? look.text : look.soft })
      g.add(paint(words, -3.4, 4, 15))
    })

    let z = 11.4
    part(pl, 'services', JSON.stringify([
      f.up.map(r => [r.s.name, r.title, r.logo, r.color, r.s.state, gb(r.size), r.to]),
      f.others.map(x => [x.name, gb(x.memory_gb)]),
      f.parked.map(r => [r.s.deployment ?? r.s.name, r.logo, r.title, gb(r.size), r.s.fits]),
    ]), (g) => {
      for (const r of f.up) {
        const on = r.s.state === 'running' || r.s.state === 'external'
        const row = new THREE.Group()
        const size = r.size && r.s.state === 'running' ? `${gb(r.size)} GB` : on ? '' : t(`fleet.state.${r.s.state}`)
        tag(row, { kind: 'service', station: st, to: r.to, name: r.s.name, tip: [r.title, size].filter(Boolean).join(' · ') })
        const c = cube(2.2, r.logo, r.title, on)
        c.position.set(-4.9, 0.34, z)
        c.userData.lift = 0.34
        row.add(c, block(2.7, 0.3, 2.7, new THREE.MeshStandardMaterial({
          color: on ? r.color : '#4a5162', emissive: on ? r.color : '#000000', emissiveIntensity: dark ? 0.5 : 0.15, roughness: 0.4,
        }), [-4.9, 0.15, z], 0.14))
        const words: Words[] = [{ text: r.title, size: 1.25, weight: 700, color: look.text }]
        if (size) words.push({ text: size, size: 0.95, weight: 600, color: look.soft })
        const text = paint(words, -3, z - words.reduce((n, w) => n + w.size * 0.62, 0), 14.5)
        row.add(text)
        g.add(row)
        z += 4
      }
      if (f.others.length) {
        if (!f.up.length) z += 2
        const shown = f.others.slice(0, 4)
        const row = tag(new THREE.Group(), {
          kind: 'layer', station: st, name: `other:${shown[0].name}`, tip: f.others.map(x => `${x.title} ${gb(x.memory_gb)} GB`).join(' · '),
        })
        shown.forEach((x, i) => {
          const c = cube(1.4, x.logo, x.title, true)
          c.position.set(-5.4 + i * 2, 0.24, z - 0.3)
          c.userData.lift = 0.24
          row.add(c, block(1.7, 0.2, 1.7, new THREE.MeshStandardMaterial({ color: OTHER_COLOR }), [-5.4 + i * 2, 0.1, z - 0.3], 0.09))
        })
        row.add(paint([{ text: `${gb(f.others.reduce((n, x) => n + x.memory_gb, 0))} GB`, size: 0.95, color: look.soft }], -5.4 + shown.length * 2 - 0.7, z - 0.9, 8))
        g.add(row)
        z += 3
      }
      if (f.parked.length) {
        g.add(paint([{ text: t('fleet.parked'), size: 0.95, weight: 600, color: look.soft }], -6.1, z - 1.3, 18))
        z += 1.5
        f.parked.forEach((r, i) => {
          const x = -5 + (i % 6) * 2.8
          const pz = z + Math.floor(i / 6) * 2.8
          const c = cube(2.2, r.logo, r.title, false)
          c.position.set(x, 0.02, pz)
          c.userData.lift = 0.02
          if (r.s.fits) c.add(block(0.5, 0.5, 0.5, new THREE.MeshStandardMaterial({ color: '#34d399', emissive: '#34d399', emissiveIntensity: 0.7 }), [0.95, 0.4, -0.95], 0.24))
          const spot = tag(new THREE.Group(), {
            kind: 'parked', station: st, service: r.s,
            tip: [r.title, r.size ? t('fleet.needs', { gb: gb(r.size) }) : t('fleet.sizeUnknown'), r.s.fits ? t('fleet.fits') : ''].filter(Boolean).join(' · '),
          })
          spot.add(c, target(2.4, 0.8, 2.4, x, pz))
          g.add(spot)
        })
        z += Math.ceil(f.parked.length / 6) * 2.8
      }
      if (!f.up.length && !f.others.length && !f.parked.length) {
        g.add(paint([{ text: t('fleet.nothing'), size: 0.95, weight: 500, color: look.soft }], -3.4, z - 1.5, 16))
        z += 1
      }
      g.userData.end = z
    })
    pl.depth = pl.parts.get('services')!.group.userData.end - 1

    const item = f.items[0]
    part(pl, 'screen', item ? JSON.stringify([item.id, item.title, m.online]) : '', (g) => {
      if (!item) return
      tag(g, { kind: 'screen', station: st, item, tip: [item.title || item.text.slice(0, 90) || t('fleet.screen.untitled'), describeService(item.service).title].join(' · ') })
      const s = kindOf(item) === 'model' ? stand(st, item) : monitor(st, item)
      s.position.set(8.1, 0, -0.9)
      g.add(s)
    })
  }

  const glowMap = radialGlowTexture()!
  const keep = new Set<THREE.Texture>([glowMap])

  // ---- the floor ------------------------------------------------------------
  const FLOOR = 1600
  const tile = paper(256, 256)
  tile.map.wrapS = tile.map.wrapT = THREE.RepeatWrapping
  tile.map.repeat.set(FLOOR / 5, FLOOR / 5)
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(FLOOR, FLOOR), new THREE.MeshBasicMaterial({ map: tile.map, toneMapped: false }))
  const shade = new THREE.Mesh(new THREE.PlaneGeometry(FLOOR, FLOOR), new THREE.ShadowMaterial({ transparent: true, depthWrite: false }))
  floor.rotation.x = shade.rotation.x = -Math.PI / 2
  floor.position.y = -0.03
  shade.receiveShadow = true
  scene.add(floor, shade)

  const bounds = new THREE.Box3()
  function arrange() {
    // Fewest metres of floor: an even grid is widest on screen for its area.
    const n = order.length
    const depth = (s: Station) => placed.get(s.key)!.depth + 4.5
    let best = { cols: 1, cost: Infinity }
    for (let cols = 1; cols <= n; cols++) {
      let z = 0
      for (let i = 0; i < n; i += cols) z += Math.max(...order.slice(i, i + cols).map(depth)) + GAP
      if (cols * CELL + z < best.cost) best = { cols, cost: cols * CELL + z }
    }
    let z = 0
    bounds.makeEmpty()
    for (let i = 0; i < n; i += best.cols) {
      const row = order.slice(i, i + best.cols)
      row.forEach((s, c) => {
        const pl = placed.get(s.key)!
        pl.root.position.set(c * CELL, 0, z)
        const tall = Math.max(9, (s.m.memory.total_gb ?? 0) * GB)
        bounds.expandByPoint(new THREE.Vector3(c * CELL + LEFT, 0, z - 4))
        bounds.expandByPoint(new THREE.Vector3(c * CELL + 12, tall, z + pl.depth))
      })
      z += Math.max(...row.map(depth)) + GAP
    }
    const mid = bounds.getCenter(new THREE.Vector3())
    const size = bounds.getSize(new THREE.Vector3())
    const reach = Math.hypot(size.x, size.z) / 2 + 14
    sun.target.position.set(mid.x, 0, mid.z)
    sun.position.set(mid.x - 45, 110, mid.z + 62)
    Object.assign(sun.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 1, far: 320 })
    sun.shadow.camera.updateProjectionMatrix()
    renderer.shadowMap.needsUpdate = true
  }

  // ---- camera ---------------------------------------------------------------
  let fitZoom = 10
  let touched = false
  let glide: { t: number; from: [THREE.Vector3, THREE.Vector3, number]; to: [THREE.Vector3, THREE.Vector3, number] } | null = null
  const FAR = 320
  const angle = () => camera.position.clone().sub(controls.target).normalize()
  function aim(target: THREE.Vector3, dir: THREE.Vector3, zoom: number, slow = true) {
    // Travel by angles, so a turn is an arc and not a dive through the floor.
    const from = [controls.target.clone(), angle(), camera.zoom] as [THREE.Vector3, THREE.Vector3, number]
    glide = { t: slow && !o.calm ? 0 : 1, from, to: [target, dir, zoom] }
    dirty = true
    if (glide.t === 1) step(0)
  }
  function step(dt: number) {
    if (!glide) return
    glide.t = Math.min(1, glide.t + dt / 0.55)
    const k = 1 - (1 - glide.t) ** 3
    const [a, b] = [new THREE.Spherical().setFromVector3(glide.from[1]), new THREE.Spherical().setFromVector3(glide.to[1])]
    let turn = b.theta - a.theta
    turn -= Math.round(turn / (Math.PI * 2)) * Math.PI * 2
    const s = new THREE.Spherical(FAR, a.phi + (b.phi - a.phi) * k, a.theta + turn * k)
    controls.target.lerpVectors(glide.from[0], glide.to[0], k)
    camera.position.setFromSpherical(s).add(controls.target)
    camera.zoom = glide.from[2] * (glide.to[2] / glide.from[2]) ** k
    camera.updateProjectionMatrix()
    if (glide.t === 1) glide = null
    dirty = true
  }
  /** Where to look, and how close, to see these corners from this direction. */
  function frame(points: THREE.Vector3[], dir: THREE.Vector3, pad: [number, number]) {
    const probe = new THREE.Object3D()
    const m = new THREE.Matrix4().lookAt(dir, new THREE.Vector3(), new THREE.Vector3(0, 1, 0))
    probe.quaternion.setFromRotationMatrix(m)
    const inv = probe.quaternion.clone().invert()
    const box = new THREE.Box3().setFromPoints(points.map(p => p.clone().applyQuaternion(inv)))
    const size = box.getSize(new THREE.Vector3())
    const zoom = Math.min((host.clientWidth - pad[0] * 2) / size.x, (host.clientHeight - pad[1] * 2) / size.y)
    const mid = box.getCenter(new THREE.Vector3()).applyQuaternion(probe.quaternion)
    // Slide along the view until the middle lands on the floor.
    mid.addScaledVector(dir, -mid.y / dir.y)
    return { mid, zoom }
  }
  const corners = (s: Station) => {
    const pl = placed.get(s.key)!
    const { x, z } = pl.root.position
    const wide = s.facts.items.length ? 12 : 9
    const tank = (s.m.memory.total_gb ?? 0) * GB + 0.3
    const out: THREE.Vector3[] = []
    for (const px of [LEFT, wide]) for (const pz of [-3.5, pl.depth]) out.push(new THREE.Vector3(x + px, 0, z + pz))
    for (const px of [-2, 2]) for (const pz of [-3.4, 3.4]) out.push(new THREE.Vector3(x + px, 8.6, z + pz))
    for (const px of [-6.4, -4]) for (const pz of [0.8, 3.2]) out.push(new THREE.Vector3(x + px, tank, z + pz))
    if (s.facts.items.length) out.push(new THREE.Vector3(x + 12, 6.1, z - 0.9))
    return out
  }
  function fit(slow = true, dir = ISO.clone()) {
    if (!order.length || !host.clientWidth) return
    const { mid, zoom } = frame(order.flatMap(corners), dir, [24, 30])
    fitZoom = zoom
    controls.minZoom = zoom * 0.5
    controls.maxZoom = Math.max(90, zoom * 3)
    aim(mid, dir, zoom, slow)
  }
  function focus(key: string) {
    const s = order.find(x => x.key === key)
    if (!s) return
    touched = true
    const { mid, zoom } = frame(corners(s), angle(), [40, 56])
    aim(mid, angle(), Math.min(zoom, controls.maxZoom))
  }
  const zoomBy = (k: number) => {
    touched = true
    const to = glide?.to ?? [controls.target.clone(), angle(), camera.zoom]
    aim(to[0], to[1], THREE.MathUtils.clamp(to[2] * k, controls.minZoom, controls.maxZoom))
  }
  const turn = (by: number) => {
    touched = true
    const to = glide?.to ?? [controls.target.clone(), angle(), camera.zoom]
    aim(to[0], to[1].clone().applyAxisAngle(new THREE.Vector3(0, 1, 0), by), to[2])
  }
  const pan = (dx: number, dy: number) => {
    touched = true
    const to = glide?.to ?? [controls.target.clone(), angle(), camera.zoom]
    const flat = new THREE.Vector3(to[1].x, 0, to[1].z).normalize()
    const right = new THREE.Vector3(flat.z, 0, -flat.x)
    aim(to[0].clone().addScaledVector(right, dx / to[2]).addScaledVector(flat, dy / to[2]), to[1], to[2])
  }
  controls.addEventListener('start', () => { touched = true; glide = null })
  controls.addEventListener('change', () => {
    dirty = true
    // Always keep some of the machines in reach.
    const c = controls.target
    const held = new THREE.Vector3(
      THREE.MathUtils.clamp(c.x, bounds.min.x, bounds.max.x), 0, THREE.MathUtils.clamp(c.z, bounds.min.z, bounds.max.z))
    camera.position.add(held.clone().sub(c))
    c.copy(held)
  })

  function resize() {
    const [w, h] = [host.clientWidth, host.clientHeight]
    if (!w || !h) return
    renderer.setSize(w, h, false)
    Object.assign(camera, { left: -w / 2, right: w / 2, top: h / 2, bottom: -h / 2 })
    camera.updateProjectionMatrix()
    if (!touched) fit(false)
    dirty = true
    draw()
  }

  // ---- pointing -------------------------------------------------------------
  const ray = new THREE.Raycaster()
  const at = new THREE.Vector2()
  let hover: THREE.Object3D | null = null
  let want: { x: number; y: number } | null = null
  const find = (x: number, y: number): THREE.Object3D | null => {
    const r = canvas.getBoundingClientRect()
    at.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1)
    ray.setFromCamera(at, camera)
    for (const h of ray.intersectObject(world, true)) {
      let n: THREE.Object3D | null = h.object
      while (n && !n.userData.hit) n = n.parent
      if (n) return n
    }
    return null
  }
  function light(obj: THREE.Object3D | null) {
    if (obj === hover) return
    hover = obj
    const hit = (obj?.userData.hit ?? null) as Hit | null
    canvas.style.cursor = hit && !(hit.kind === 'service' && !hit.to) && hit.kind !== 'layer' ? 'pointer' : ''
    // The program under the pointer keeps its color in the memory tower.
    const name = hit && (hit.kind === 'service' || hit.kind === 'layer') ? hit.name : null
    for (const [key, pl] of placed) {
      const mine = name !== null && hit!.station.key === key
      pl.parts.get('memory')?.group.traverse((n) => {
        if (!n.userData.layer) return
        const mat = (n as THREE.Mesh).material as THREE.MeshStandardMaterial
        const dim = mine && n.userData.layer !== name
        mat.transparent = dim
        mat.opacity = dim ? 0.25 : 1
        mat.needsUpdate = true
      })
    }
    o.onHover(hit)
    dirty = true
  }
  let press: { x: number; y: number; id: number } | null = null
  const down = (e: PointerEvent) => { press = e.button === 0 && e.isPrimary ? { x: e.clientX, y: e.clientY, id: e.pointerId } : null }
  const move = (e: PointerEvent) => {
    if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 6) press = null
    if (e.pointerType === 'mouse') want = e.buttons ? null : { x: e.clientX, y: e.clientY }
    if (e.buttons && hover) light(null)
  }
  const up = (e: PointerEvent) => {
    if (!press || press.id !== e.pointerId) return
    press = null
    const hit = find(e.clientX, e.clientY)?.userData.hit as Hit | undefined
    if (!hit) return
    if (hit.kind === 'machine') focus(hit.station.key)
    else if (hit.kind === 'screen' && shows.has(hit.station.key)) shows.get(hit.station.key)!.toggle()
    else o.onPick(hit)
  }
  const leave = () => { want = null; light(null) }
  canvas.addEventListener('pointerdown', down)
  canvas.addEventListener('pointermove', move)
  canvas.addEventListener('pointerup', up)
  canvas.addEventListener('pointerleave', leave)

  // ---- every frame ----------------------------------------------------------
  let raf = 0
  let last = performance.now()
  let odd = false
  let percent = -1
  const draw = () => renderer.render(scene, camera)
  function loop(now: number) {
    raf = requestAnimationFrame(loop)
    const dt = Math.min((now - last) / 1000, 0.1)
    last = now
    if (glide) step(dt)
    else controls.update()
    const z = camera.position.z - controls.target.z
    if (behind ? z > 12 : z < -12) {
      behind = !behind
      world.traverse((n) => { if (n.userData.words) n.rotation.z = behind ? Math.PI : 0 })
      dirty = true
    }
    if (want) { light(find(want.x, want.y)); want = null }
    for (const s of shows.values()) s.tick?.(now / 1000)
    for (const pl of placed.values()) {
      for (const n of pl.parts.get('services')?.lifts ?? []) {
        const to = n.userData.lift + (hover && n.parent === hover ? 0.5 : 0)
        if (Math.abs(n.position.y - to) > 0.004) { n.position.y += (to - n.position.y) * Math.min(1, dt * 14); dirty = true }
      }
    }
    if (!o.calm) {
      for (const pl of placed.values()) for (const f of pl.parts.get('machine')?.fans ?? []) f.rotation.z -= dt * 5
      for (const s of spinning.values()) s.rotation.y += dt * 0.5
    }
    // Idle motion runs at half speed to go easy on laptops.
    odd = !odd
    if (dirty || (!o.calm && odd)) { dirty = false; draw() }
    const p = Math.round((camera.zoom / fitZoom) * 100)
    if (p !== percent) { percent = p; o.onView(p) }
  }

  const watcher = new ResizeObserver(resize)
  watcher.observe(host)
  raf = requestAnimationFrame(loop)

  return {
    set(stations: Station[], isDark: boolean, fontFamily: string) {
      dark = isDark
      look = isDark ? LOOK.dark : LOOK.light
      font = fontFamily
      scene.background = new THREE.Color(look.floor)
      scene.environmentIntensity = look.sky
      sun.intensity = look.sun
      ;(shade.material as THREE.ShadowMaterial).opacity = look.shadow
      tile.x.fillStyle = look.floor
      tile.x.fillRect(0, 0, 256, 256)
      tile.x.strokeStyle = look.grid
      tile.x.lineWidth = 3
      tile.x.strokeRect(0, 0, 256, 256)
      tile.map.needsUpdate = true

      const before = [...placed.keys()].join()
      light(null)
      order = stations
      for (const [key, pl] of placed) {
        if (stations.some(s => s.key === key)) continue
        for (const p of pl.parts.values()) clear(p)
        pl.root.removeFromParent()
        placed.delete(key)
      }
      for (const s of stations) {
        let pl = placed.get(s.key)
        if (!pl) {
          pl = { root: new THREE.Group(), parts: new Map(), depth: 0 }
          world.add(pl.root)
          placed.set(s.key, pl)
        }
        furnish(pl, s)
      }
      arrange()
      if (!touched || [...placed.keys()].join() !== before) { touched = false; fit(before !== '') }
      dirty = true
    },
    fit: () => { touched = false; fit() },
    focus, zoomBy, turn, pan,
    /** Where each thing is on the page right now. For tests. */
    spots() {
      const r = canvas.getBoundingClientRect()
      const out: Array<{ kind: string; tip: string; x: number; y: number }> = []
      world.updateMatrixWorld(true)
      world.traverse((n) => {
        const hit = n.userData.hit as Hit | undefined
        if (!hit) return
        const box = new THREE.Box3()
        n.traverse((c) => { if (c instanceof THREE.Mesh && c.geometry.type !== 'PlaneGeometry') box.expandByObject(c) })
        if (box.isEmpty()) return
        const v = box.getCenter(new THREE.Vector3()).project(camera)
        out.push({ kind: hit.kind, tip: hit.tip, x: r.left + ((v.x + 1) / 2) * r.width, y: r.top + ((1 - v.y) / 2) * r.height })
      })
      return out
    },
    hush: () => { for (const s of shows.values()) s.stop() },
    destroy() {
      cancelAnimationFrame(raf)
      watcher.disconnect()
      canvas.removeEventListener('pointerdown', down)
      canvas.removeEventListener('pointermove', move)
      canvas.removeEventListener('pointerup', up)
      canvas.removeEventListener('pointerleave', leave)
      controls.dispose()
      for (const pl of placed.values()) for (const p of pl.parts.values()) clear(p)
      dispose(scene)
      glowMap.dispose()
      env.dispose()
      pmrem.dispose()
      renderer.dispose()
      renderer.forceContextLoss()
      canvas.remove()
    },
  }
}
