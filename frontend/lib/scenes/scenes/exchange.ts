// "Give and take": who asks, and whose machine answers.
//
// A small world seen from above and to one side. Around the edge stand the
// callers: people (a head on a body) and agents (small lime robots). Nearer
// the middle are members' machines: towers of different sizes, a small gold
// box, a laptop. In the centre is the club, because every request passes
// through it.
//
// A request leaves a caller as a small light with a tail, arcs to the club,
// and on to a machine, whose fan spins and side lights up while it works. The
// answer then travels back as the thing it is:
//
//   text    a stream of tokens, one after another
//   image   a picture (a real generated one) on a card
//   speech  sound waves spreading as they go
//   music   notes bobbing along
//   video   a wide film frame
//   shape   a small solid, turning
//
// One caller and one machine stand on the same dashed ring: that member keeps
// their machine to themselves, and only their own requests go to it.
//
// Words are not drawn here. The scene reports where its labels belong
// (`emit('labels', [...])`, as fractions of the panel) and the page draws them.

import type * as T from 'three'
import { easeBack, easeInOut, hash, loadMesh, ramp, seeded, sparks, type SceneFactory } from '../stage'
import { SIGNALS, roleColor, signalColor, type Signal } from '../theme'

export interface ExchangeOptions {
  callers?: number
  /** Real generated pictures, for the cards that fly back. */
  art?: string[]
  /** A real generated 3D model (coarse mesh), for the solids that fly back. */
  mesh?: string
}

/** A place the page should put a label: `x`,`y` are 0..1 across and down the panel. */
export interface ExchangeLabel { key: string; x: number; y: number; show: boolean }

const R_CALLERS = 6.1
const R_MACHINES = 3.2
const JOBS = 9
const TRAIL = 12
const TOKENS = 7
const WAVES = 4

// The stages of one request, as fractions of its life.
const OUT = 0.16
const ON = 0.31
const WORK = 0.52
const BACK = 0.72
const HOME = 0.92

/** Small white pictures used on the flying pieces, drawn once into one texture. */
function glyphs(THREE: typeof T, keep: <X extends { dispose(): void }>(x: X) => X) {
  const S = 64
  const cv = document.createElement('canvas')
  cv.width = S * 2
  cv.height = S
  const g = cv.getContext('2d')!
  g.fillStyle = g.strokeStyle = '#fff'
  g.lineWidth = 5
  g.lineJoin = g.lineCap = 'round'
  // A pair of joined notes.
  g.beginPath(); g.ellipse(22, 45, 8, 6, -0.4, 0, 7); g.fill()
  g.beginPath(); g.ellipse(44, 40, 8, 6, -0.4, 0, 7); g.fill()
  g.beginPath(); g.moveTo(29, 44); g.lineTo(29, 16); g.lineTo(51, 12); g.lineTo(51, 39); g.stroke()
  // A play triangle.
  g.translate(S, 0)
  g.beginPath(); g.moveTo(22, 16); g.lineTo(48, 32); g.lineTo(22, 48); g.closePath(); g.fill()
  const atlas = keep(new THREE.CanvasTexture(cv))
  const cut = (i: number) => {
    const tex = keep(atlas.clone())
    tex.repeat.set(0.5, 1)
    tex.offset.set(i / 2, 0)
    tex.needsUpdate = true
    return tex
  }
  return { note: cut(0), play: cut(1) }
}

const exchange: SceneFactory<ExchangeOptions> = async (ctx) => {
  const { THREE, palette: P, scene } = ctx
  const rnd = seeded(21)
  const nCallers = ctx.options?.callers ?? 12
  const cam = ctx.camera as T.PerspectiveCamera
  cam.fov = 30
  const world = new THREE.Group()
  scene.add(world)

  const hue = Object.fromEntries(SIGNALS.map((s) => [s, new THREE.Color(signalColor(P, s))])) as Record<Signal, T.Color>
  const cPrivate = new THREE.Color(roleColor(P, 'private'))
  const cMachine = new THREE.Color(roleColor(P, 'machine'))
  const cInk = new THREE.Color(P.ink)
  const cGround = new THREE.Color(P.ground)
  const black = new THREE.Color('#000000')

  // Light for the solid things.
  scene.add(new THREE.HemisphereLight('#ffffff', P.additive ? '#1a2050' : '#d8d2c2', P.additive ? 1.5 : 2.4))
  const sun = new THREE.DirectionalLight('#ffffff', P.additive ? 2.2 : 1.6)
  sun.position.set(-5, 9, 6)
  scene.add(sun)

  const lambert = (color: string | T.Color, extra: T.MeshLambertMaterialParameters = {}) => ctx.keep(new THREE.MeshLambertMaterial({ color, ...extra }))
  const basic = (color: string | T.Color, opacity = 1) => ctx.keep(new THREE.MeshBasicMaterial({ color, transparent: opacity < 1, opacity }))
  const body = lambert(P.additive ? '#2a3162' : '#f1ece0')
  const dark = lambert(P.additive ? '#141a3c' : '#cfc8b6')

  // ── the ground: a round table with guide rings ───────────────────────────
  const table = new THREE.Mesh(ctx.keep(new THREE.CylinderGeometry(7.6, 7.6, 0.16, 96)), lambert(P.additive ? '#0f1538' : '#f4efe4'))
  table.position.y = -0.08
  world.add(table)
  const ring = (r: number, color: string, opacity: number, dashed = false, y = 0.012) => {
    const pts = Array.from({ length: 129 }, (_, i) => new THREE.Vector3(Math.cos((i / 128) * Math.PI * 2) * r, y, Math.sin((i / 128) * Math.PI * 2) * r))
    const geo = ctx.keep(new THREE.BufferGeometry().setFromPoints(pts))
    const mat = dashed
      ? ctx.keep(new THREE.LineDashedMaterial({ color, transparent: true, opacity, dashSize: 0.2, gapSize: 0.16 }))
      : ctx.keep(new THREE.LineBasicMaterial({ color, transparent: true, opacity }))
    const l = new THREE.Line(geo, mat)
    if (dashed) l.computeLineDistances()
    return l
  }
  world.add(ring(R_MACHINES, P.dim, 0.5), ring(R_CALLERS, P.dim, 0.4), ring(7.45, P.line, 0.9))
  const orbit = ring((R_MACHINES + R_CALLERS) / 2, P.dim, 0.3, true)
  world.add(orbit)

  // ── the club: a short tower with turning rings ───────────────────────────
  const hub = new THREE.Group()
  world.add(hub)
  hub.add(new THREE.Mesh(ctx.keep(new THREE.CylinderGeometry(0.72, 0.86, 0.5, 48)), body).translateY(0.25))
  hub.add(new THREE.Mesh(ctx.keep(new THREE.CylinderGeometry(0.5, 0.56, 0.5, 48)), dark).translateY(0.75))
  const hubCap = new THREE.Mesh(ctx.keep(new THREE.CylinderGeometry(0.52, 0.52, 0.06, 48)), basic(P.amber))
  hubCap.position.y = 1.03
  hub.add(hubCap)
  const halo = (r: number, y: number, color: string) => {
    const m = new THREE.Mesh(ctx.keep(new THREE.TorusGeometry(r, 0.022, 8, 64)), basic(color, 0.9))
    m.rotation.x = Math.PI / 2
    m.position.y = y
    hub.add(m)
    return m
  }
  const halos = [halo(0.95, 0.62, P.sky), halo(1.1, 0.9, P.pink), halo(0.8, 1.25, P.teal)]
  const HUB_TOP = 1.5

  // ── machines ─────────────────────────────────────────────────────────────
  const fanGeo = ctx.keep(new THREE.TorusGeometry(0.16, 0.035, 6, 20))
  const bladeGeo = ctx.keep(new THREE.BoxGeometry(0.3, 0.02, 0.05))
  const KINDS = ['tower', 'tower', 'box', 'tower', 'laptop', 'tower', 'tower'] as const
  const machines = KINDS.map((kind, i) => {
    const a = (i / KINDS.length) * Math.PI * 2 + 0.45
    const x = Math.cos(a) * R_MACHINES
    const z = Math.sin(a) * R_MACHINES
    const g = new THREE.Group()
    g.position.set(x, 0, z)
    g.rotation.y = -a + Math.PI / 2 // face outwards along the ring
    world.add(g)
    const lightMat = basic(P.amber, 0.9)
    let top = 1
    const fans: T.Object3D[] = []
    const fan = (px: number, py: number, pz: number) => {
      const f = new THREE.Group()
      f.add(new THREE.Mesh(fanGeo, dark), new THREE.Mesh(bladeGeo, lightMat), new THREE.Mesh(bladeGeo, lightMat).rotateZ(Math.PI / 2))
      f.position.set(px, py, pz)
      g.add(f)
      fans.push(f)
    }
    if (kind === 'tower') {
      const s = 0.8 + rnd() * 0.45
      top = 1.15 * s
      g.add(new THREE.Mesh(ctx.keep(new THREE.BoxGeometry(0.52 * s, top, 0.86 * s)), body).translateY(top / 2))
      // A lit side window and a strip along the front edge.
      g.add(new THREE.Mesh(ctx.keep(new THREE.PlaneGeometry(0.6 * s, top * 0.6)), lightMat).translateX(0.262 * s).translateY(top * 0.55).rotateY(Math.PI / 2))
      g.add(new THREE.Mesh(ctx.keep(new THREE.BoxGeometry(0.04, top * 0.9, 0.04)), lightMat).translateX(-0.2 * s).translateY(top / 2).translateZ(0.44 * s))
      fan(0, top * 0.68, 0.435 * s)
      fan(0, top * 0.32, 0.435 * s)
    } else if (kind === 'box') {
      // A small, dense desktop box.
      top = 0.36
      g.add(new THREE.Mesh(ctx.keep(new THREE.BoxGeometry(0.9, top, 0.9)), lambert(P.additive ? '#8a6a2a' : '#e3c57c')).translateY(top / 2))
      g.add(new THREE.Mesh(ctx.keep(new THREE.BoxGeometry(0.92, 0.05, 0.92)), lightMat).translateY(top * 0.5))
    } else {
      // A laptop, open.
      top = 0.62
      g.add(new THREE.Mesh(ctx.keep(new THREE.BoxGeometry(0.95, 0.05, 0.66)), body).translateY(0.03))
      const lid = new THREE.Group()
      lid.position.set(0, 0.05, -0.33)
      lid.rotation.x = -0.32
      lid.add(new THREE.Mesh(ctx.keep(new THREE.BoxGeometry(0.95, 0.62, 0.04)), body).translateY(0.31))
      lid.add(new THREE.Mesh(ctx.keep(new THREE.PlaneGeometry(0.85, 0.52)), lightMat).translateY(0.31).translateZ(0.022))
      g.add(lid)
    }
    return { x, z, g, top, fans, light: lightMat, heat: 0, tint: cMachine, spin: rnd() * 6 }
  })

  // ── callers: people and agents ───────────────────────────────────────────
  const personMat = lambert(P.additive ? '#e9ecff' : '#2a2f5c')
  const agentMat = lambert(roleColor(P, 'agent'))
  const eyeMat = basic(P.additive ? '#0b1030' : '#ffffff')
  const coneGeo = ctx.keep(new THREE.ConeGeometry(0.21, 0.52, 20))
  const headGeo = ctx.keep(new THREE.SphereGeometry(0.15, 20, 14))
  const botBody = ctx.keep(new THREE.BoxGeometry(0.34, 0.3, 0.26))
  const botHead = ctx.keep(new THREE.BoxGeometry(0.28, 0.2, 0.22))
  const eyeGeo = ctx.keep(new THREE.SphereGeometry(0.034, 8, 6))
  const antennaGeo = ctx.keep(new THREE.CylinderGeometry(0.012, 0.012, 0.16, 6))
  const callers = Array.from({ length: nCallers }, (_, i) => {
    const a = (i / nCallers) * Math.PI * 2 + (rnd() - 0.5) * 0.16
    const r = R_CALLERS + (rnd() - 0.5) * 0.5
    const x = Math.cos(a) * r
    const z = Math.sin(a) * r
    const agent = i % 3 === 1
    const g = new THREE.Group()
    g.position.set(x, 0, z)
    g.rotation.y = -a - Math.PI / 2 // face the middle
    if (agent) {
      g.add(new THREE.Mesh(botBody, agentMat).translateY(0.2))
      g.add(new THREE.Mesh(botHead, agentMat).translateY(0.47))
      g.add(new THREE.Mesh(eyeGeo, eyeMat).translateX(-0.07).translateY(0.48).translateZ(0.11))
      g.add(new THREE.Mesh(eyeGeo, eyeMat).translateX(0.07).translateY(0.48).translateZ(0.11))
      g.add(new THREE.Mesh(antennaGeo, agentMat).translateY(0.65))
      g.add(new THREE.Mesh(eyeGeo, basic(P.pink)).translateY(0.74))
    } else {
      g.add(new THREE.Mesh(coneGeo, personMat).translateY(0.26))
      g.add(new THREE.Mesh(headGeo, personMat).translateY(0.6))
    }
    world.add(g)
    return { x, z, agent, g, hit: 0 }
  })

  // The private pair stand on the same dashed ring.
  const OWNER = 0
  const OWN_MACHINE = 0
  const ownA = ring(0.5, roleColor(P, 'private'), 1, true, 0.02)
  ownA.position.set(callers[OWNER].x, 0, callers[OWNER].z)
  const ownB = ring(0.85, roleColor(P, 'private'), 1, true, 0.02)
  ownB.position.set(machines[OWN_MACHINE].x, 0, machines[OWN_MACHINE].z)
  world.add(ownA, ownB)

  // ── things in flight ─────────────────────────────────────────────────────
  const glow = sparks(ctx, JOBS * 3 + machines.length + 2)
  const core = sparks(ctx, JOBS * (TRAIL + 1), { hard: 0.45 })
  world.add(glow.object, core.object)

  // Tokens: small bars, one after another.
  const tokenMesh = new THREE.InstancedMesh(ctx.keep(new THREE.BoxGeometry(0.3, 0.1, 0.1)), basic('#ffffff'), JOBS * TOKENS)
  tokenMesh.frustumCulled = false
  world.add(tokenMesh)
  // Sound: rings that spread as they travel.
  const waveMesh = new THREE.InstancedMesh(ctx.keep(new THREE.TorusGeometry(0.2, 0.022, 6, 28)), basic('#ffffff'), JOBS * WAVES)
  waveMesh.frustumCulled = false
  world.add(waveMesh)

  const icons = glyphs(THREE, ctx.keep)
  const loader = new THREE.TextureLoader()
  const art = (ctx.options?.art ?? []).map((src) => {
    const slot = { tex: null as T.Texture | null, shape: 1 }
    loader.load(src, (tex) => {
      tex.colorSpace = THREE.SRGBColorSpace
      slot.tex = ctx.keep(tex)
      slot.shape = tex.image.width / tex.image.height
    })
    return slot
  })
  const solidGeo = (ctx.options?.mesh ? await loadMesh(THREE, ctx.options.mesh) : null) ?? new THREE.IcosahedronGeometry(1, 1)
  ctx.keep(solidGeo)

  const sprite = (map: T.Texture | null, color: string | T.Color = '#ffffff') => {
    const s = new THREE.Sprite(ctx.keep(new THREE.SpriteMaterial({ map, color, transparent: true, depthWrite: false })))
    s.visible = false
    world.add(s)
    return s
  }
  const jobs = Array.from({ length: JOBS }, (_, j) => {
    const frame = sprite(null) // the card's border
    const card = sprite(null)
    const play = sprite(icons.play)
    const notes = [sprite(icons.note), sprite(icons.note), sprite(icons.note)]
    const solid = new THREE.Mesh(solidGeo, ctx.keep(new THREE.MeshNormalMaterial({ flatShading: true })))
    solid.visible = false
    world.add(solid)
    return { frame, card, play, notes, solid, start: j * 0.74 - 3, length: 6.2 + rnd() * 1.6, shownArt: -1 }
  })

  // A request's position at fraction `u` of its life: caller → club → machine
  // in two arcs, a wait, then the same way back.
  const at = new THREE.Vector3()
  const ahead = new THREE.Vector3()
  const arc = (out: T.Vector3, ax: number, ay: number, az: number, bx: number, by: number, bz: number, lift: number, u: number) => {
    const v = 1 - u
    const my = (ay + by) / 2 + lift
    out.set(
      v * v * ax + 2 * v * u * ((ax + bx) / 2) + u * u * bx,
      v * v * ay + 2 * v * u * my + u * u * by,
      v * v * az + 2 * v * u * ((az + bz) / 2) + u * u * bz,
    )
  }
  const where = (out: T.Vector3, u: number, c: (typeof callers)[number], m: (typeof machines)[number]) => {
    const mt = m.top + 0.25
    if (u < OUT) arc(out, c.x, 0.85, c.z, 0, HUB_TOP, 0, 1.5, easeInOut(ramp(u, 0, OUT)))
    else if (u < ON) arc(out, 0, HUB_TOP, 0, m.x, mt, m.z, 1.1, easeInOut(ramp(u, OUT, ON)))
    else if (u < WORK) out.set(m.x, mt, m.z)
    else if (u < BACK) arc(out, m.x, mt, m.z, 0, HUB_TOP, 0, 1.1, easeInOut(ramp(u, WORK, BACK)))
    else arc(out, 0, HUB_TOP, 0, c.x, 0.85, c.z, 1.5, easeInOut(ramp(u, BACK, HOME)))
  }

  // Labels: fixed things first, then one per answer in flight.
  const anchors: Array<{ key: string; at: T.Vector3 }> = [
    { key: 'club', at: new THREE.Vector3(0, 2.1, 0) },
    { key: 'machine', at: new THREE.Vector3(machines[3].x, machines[3].top + 0.55, machines[3].z) },
    { key: 'private', at: new THREE.Vector3(machines[OWN_MACHINE].x, machines[OWN_MACHINE].top + 0.55, machines[OWN_MACHINE].z) },
    { key: 'person', at: new THREE.Vector3(callers[3].x, 1.2, callers[3].z) },
    { key: 'agent', at: new THREE.Vector3(callers[4].x, 1.25, callers[4].z) },
  ]
  const labels: ExchangeLabel[] = [
    ...anchors.map((a) => ({ key: a.key, x: 0, y: 0, show: false })),
    ...jobs.map((_, j) => ({ key: `job${j}`, x: 0, y: 0, show: false })),
  ]
  const kinds: string[] = jobs.map(() => 'text')
  const projected = new THREE.Vector3()
  const project = (p: T.Vector3, label: ExchangeLabel, show: boolean) => {
    projected.copy(p).applyMatrix4(world.matrixWorld).project(cam)
    label.x = projected.x * 0.5 + 0.5
    label.y = -projected.y * 0.5 + 0.5
    label.show = show && projected.z < 1 && label.x > 0.03 && label.x < 0.97 && label.y > 0.04 && label.y < 0.97
  }

  const dummy = new THREE.Object3D()
  const tmp = new THREE.Color()
  let dist = 21.5
  const hideInstance = (mesh: T.InstancedMesh, i: number) => {
    dummy.position.set(0, -50, 0)
    dummy.scale.setScalar(0)
    dummy.updateMatrix()
    mesh.setMatrixAt(i, dummy.matrix)
  }

  return {
    poster: 7.5,
    resize({ aspect }) {
      // Tall screens stand further back to hold the whole table.
      dist = Math.max(21.5, 32 / aspect)
    },
    update(t) {
      // A slow sway rather than a full turn, so labels stay readable.
      world.rotation.y = Math.sin(t * 0.11) * 0.32 + 0.2
      cam.position.set(0, dist * 0.62, dist * 0.79)
      cam.lookAt(0, 0.2, 0.4)
      cam.updateMatrixWorld()
      world.updateMatrixWorld()
      halos.forEach((h, i) => { h.rotation.z = t * (0.5 + i * 0.3) * (i % 2 ? -1 : 1) })
      orbit.rotation.y = t * 0.04
      ownA.rotation.y = t * 0.5
      ownB.rotation.y = -t * 0.5
      machines.forEach((m) => { m.heat = 0 })
      callers.forEach((c) => { c.hit = 0 })
      let hubPulse = 0
      let g = 0
      let k = 0

      jobs.forEach((job, j) => {
        const local = t - job.start
        const round = Math.floor(local / job.length)
        const u = (((local % job.length) + job.length) % job.length) / job.length
        // The owner's requests always go to their own machine; nobody else's do.
        const seed = j * 17.3 + round * 3.7
        const own = (((round + j) % 5) + 5) % 5 === 0
        const caller = callers[own ? OWNER : 1 + Math.floor(hash(seed) * (nCallers - 1))]
        const machine = machines[own ? OWN_MACHINE : 1 + Math.floor(hash(seed + 1) * (machines.length - 1))]
        // Each job keeps to a kind for a while, so every kind is usually in flight.
        const signal = SIGNALS[(((j + round) % SIGNALS.length) + SIGNALS.length) % SIGNALS.length]
        const colour = own ? cPrivate : hue[signal]
        const asking = u < ON
        const working = u >= ON && u < WORK
        const answering = u >= WORK && u < HOME
        kinds[j] = signal

        // The request: a light with a tail.
        for (let i = 0; i <= TRAIL; i++) {
          const ui = u - i * 0.0045
          if (!asking || ui < 0) { core.hide(k++); continue }
          where(at, ui, caller, machine)
          const f = 1 - i / (TRAIL + 1)
          core.set(k++, at.x, at.y, at.z, colour, (i ? 0.2 : 0.3) * f, i ? 0.7 * f : 1)
        }
        where(at, Math.min(u, HOME), caller, machine)
        if (asking) glow.set(g++, at.x, at.y, at.z, colour, 1, P.additive ? 0.4 : 0.2)
        else glow.hide(g++)

        // Working: the machine lights up in the job's colour and its fan spins.
        if (working) {
          const w = ramp(u, ON, WORK)
          const heat = 0.45 + 0.55 * Math.sin(Math.min(1, w * 1.1) * Math.PI)
          if (heat > machine.heat) { machine.heat = heat; machine.tint = colour }
        }
        const burst = ramp(u, WORK, WORK + 0.05)
        if (u >= WORK && burst < 1) glow.set(g++, machine.x, machine.top + 0.2, machine.z, colour, 1.2 + 2.4 * burst, (P.additive ? 0.5 : 0.28) * (1 - burst))
        else glow.hide(g++)
        const land = ramp(u, HOME - 0.01, 1)
        if (u >= HOME - 0.01) {
          glow.set(g++, caller.x, 0.5, caller.z, colour, 0.7 + 2.2 * land, (P.additive ? 0.55 : 0.3) * (1 - land))
          caller.hit = Math.max(caller.hit, 1 - land)
        } else glow.hide(g++)
        if (Math.abs(u - OUT) < 0.03 || Math.abs(u - BACK) < 0.03) hubPulse = Math.max(hubPulse, 1 - Math.min(Math.abs(u - OUT), Math.abs(u - BACK)) / 0.03)

        // The answer, as the thing it is. Everything grows a little on the way home.
        const grow = easeBack(ramp(u, WORK, WORK + 0.06)) * (1 - ramp(u, HOME - 0.03, HOME)) * (0.85 + 0.35 * ramp(u, WORK, HOME))
        const show = answering && grow > 0.01
        const is = (s: Signal) => show && signal === s

        for (let i = 0; i < TOKENS; i++) {
          const ui = u - i * 0.02
          const n = j * TOKENS + i
          if (!is('text') || ui < WORK) { hideInstance(tokenMesh, n); continue }
          where(at, ui, caller, machine)
          where(ahead, ui + 0.004, caller, machine)
          dummy.position.copy(at)
          dummy.lookAt(ahead)
          dummy.rotateY(Math.PI / 2)
          dummy.scale.set((0.6 + 0.7 * hash(seed + i * 1.7)) * grow, grow, grow)
          dummy.updateMatrix()
          tokenMesh.setMatrixAt(n, dummy.matrix)
          tokenMesh.setColorAt(n, tmp.copy(colour).lerp(P.additive ? cInk : cGround, 0.25 * hash(seed + i)))
        }
        for (let i = 0; i < WAVES; i++) {
          const ui = u - i * 0.022
          const n = j * WAVES + i
          if (!is('speech') || ui < WORK) { hideInstance(waveMesh, n); continue }
          where(at, ui, caller, machine)
          where(ahead, ui + 0.004, caller, machine)
          dummy.position.copy(at)
          dummy.lookAt(ahead)
          // Rings behind the first are wider: the sound spreads.
          dummy.scale.setScalar(grow * (0.7 + i * 0.5 + 0.12 * Math.sin(t * 9 - i)))
          dummy.updateMatrix()
          waveMesh.setMatrixAt(n, dummy.matrix)
          waveMesh.setColorAt(n, tmp.copy(colour).lerp(P.additive ? black : cGround, i * 0.2))
        }
        where(at, Math.min(u, HOME), caller, machine)

        const picture = is('image') || is('video')
        job.card.visible = job.frame.visible = picture
        job.play.visible = is('video')
        if (picture && art.length) {
          const pick = Math.floor(hash(seed + 5) * art.length)
          const slot = art[pick]
          const cardMat = job.card.material
          if (job.shownArt !== pick && slot.tex) {
            cardMat.map = slot.tex
            cardMat.needsUpdate = true
            job.shownArt = pick
          }
          // A film frame is wide whatever the picture; a picture keeps its shape.
          const wide = signal === 'video' ? 1.78 : Math.min(1.5, Math.max(0.7, slot.shape))
          const h = (signal === 'video' ? 0.62 : 0.8) * grow
          job.card.position.copy(at)
          job.card.scale.set(h * wide, h, 1)
          job.frame.position.copy(at)
          job.frame.scale.set(h * wide + 0.09 * grow, h + (signal === 'video' ? 0.26 : 0.09) * grow, 1)
          job.frame.material.color.copy(signal === 'video' ? (P.additive ? black : cInk) : colour)
          job.frame.renderOrder = 1
          job.card.renderOrder = 2
          job.play.position.copy(at)
          job.play.scale.setScalar(0.3 * grow)
          job.play.renderOrder = 3
        }
        job.notes.forEach((n, i) => {
          n.visible = is('music')
          if (!n.visible) return
          where(ahead, Math.max(WORK, u - i * 0.03), caller, machine)
          n.position.set(ahead.x, ahead.y + Math.sin(t * 5 + i * 1.8) * 0.18, ahead.z)
          n.scale.setScalar((0.5 - i * 0.08) * grow)
          n.material.color.copy(colour)
          n.material.rotation = Math.sin(t * 3 + i) * 0.3
        })
        job.solid.visible = is('shape')
        if (job.solid.visible) {
          job.solid.position.copy(at)
          job.solid.scale.setScalar(0.42 * grow)
          job.solid.rotation.set(0.3, t * 2.2 + j, 0)
        }
        // Name the answer while it is out in the open, not over the club.
        project(at, labels[anchors.length + j], show && at.x * at.x + at.z * at.z > 4.5)
      })

      machines.forEach((m) => {
        m.light.color.copy(m.heat > 0.02 ? m.tint : cMachine)
        m.light.opacity = 0.35 + 0.65 * m.heat
        m.spin += 0.02 + m.heat * 0.5
        m.fans.forEach((f) => { f.rotation.z = m.spin })
        m.g.scale.setScalar(1 + 0.05 * m.heat)
        glow.set(g++, m.x, m.top * 0.6, m.z, m.heat > 0.02 ? m.tint : cMachine, 2.6, (P.additive ? 0.1 : 0.05) + m.heat * (P.additive ? 0.3 : 0.16))
      })
      callers.forEach((c, i) => {
        // A small hop when an answer lands.
        c.g.position.y = 0.04 * Math.sin(t * 1.4 + i * 2.1) + 0.04 + 0.22 * Math.sin(c.hit * Math.PI)
      })
      glow.set(g++, 0, 1.1, 0, tmp.set(P.amber), 3.6, (P.additive ? 0.16 : 0.08) + 0.3 * hubPulse)
      while (g < glow.count) glow.hide(g++)
      glow.commit()
      core.commit()
      tokenMesh.instanceMatrix.needsUpdate = true
      waveMesh.instanceMatrix.needsUpdate = true
      if (tokenMesh.instanceColor) tokenMesh.instanceColor.needsUpdate = true
      if (waveMesh.instanceColor) waveMesh.instanceColor.needsUpdate = true
      hubCap.scale.setScalar(1 + 0.25 * hubPulse)

      anchors.forEach((a, i) => project(a.at, labels[i], true))
      ctx.emit('labels', labels)
      ctx.emit('kinds', kinds)
    },
  }
}

export default exchange
