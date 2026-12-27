// The same computers as lib/fleet/hardware.ts, built as solid objects for the 3D
// view. One unit is ten hardware units. Every model stands on y = 0, centred,
// with its front toward +z and the side you can see into toward +x.
import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js'
import { HARDWARE, isLight, type Appearance } from '@/lib/fleet/hardware'

export interface Built {
  group: THREE.Group
  /** Turned a little every frame, around their own z axis. */
  fans: THREE.Object3D[]
}

type Mat = THREE.Material
const std = (color: string, o: Partial<THREE.MeshStandardMaterialParameters> = {}) =>
  new THREE.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.15, ...o })
const lit = (color: string, power = 1.6) => std('#000000', { emissive: color, emissiveIntensity: power })

export function block(w: number, h: number, d: number, mat: Mat, at: [number, number, number], r = 0): THREE.Mesh {
  const geo = r ? new RoundedBoxGeometry(w, h, d, 4, Math.min(r, w / 2, h / 2, d / 2)) : new THREE.BoxGeometry(w, h, d)
  const m = new THREE.Mesh(geo, mat)
  m.position.set(...at)
  m.castShadow = true
  m.receiveShadow = true
  return m
}

function fan(r: number, glow: string, on: boolean, fans: THREE.Object3D[]): THREE.Group {
  const g = new THREE.Group()
  const back = new THREE.Mesh(new THREE.CircleGeometry(r, 32), std('#07080c', { roughness: 0.9 }))
  const rim = new THREE.Mesh(new THREE.TorusGeometry(r, r * 0.09, 10, 40), on ? lit(glow) : std('#3a4150'))
  rim.position.z = 0.06
  const rotor = new THREE.Group()
  rotor.position.z = 0.07
  const blade = std('#59627a', { roughness: 0.4 })
  const geo = new THREE.BoxGeometry(r * 0.66, r * 0.3, 0.03)
  for (let i = 0; i < 7; i++) {
    const arm = new THREE.Group()
    arm.rotation.z = (i / 7) * Math.PI * 2
    const b = new THREE.Mesh(geo, blade)
    b.position.x = r * 0.52
    b.rotation.x = 0.5
    arm.add(b)
    rotor.add(arm)
  }
  const hub = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.24, r * 0.24, 0.12, 20), std('#8089a0', { metalness: 0.5 }))
  hub.rotation.x = Math.PI / 2
  rotor.add(hub)
  if (on) fans.push(rotor)
  g.add(back, rim, rotor)
  return g
}

function cable(points: number[][], color: string): THREE.Mesh {
  const curve = new THREE.CatmullRomCurve3(points.map(p => new THREE.Vector3(...(p as [number, number, number]))))
  const m = new THREE.Mesh(new THREE.TubeGeometry(curve, 24, 0.07, 8), std(color, { roughness: 0.7 }))
  m.castShadow = true
  return m
}

function tower(look: Appearance, color: string, glow: string, on: boolean): Built {
  const [W, H, D] = [3.4, 8.2, 6.8]
  const Y = 0.3
  const g = new THREE.Group()
  const fans: THREE.Object3D[] = []
  const shell = std(color, { roughness: 0.42, metalness: 0.25 })
  const dark = std('#0b0d12', { roughness: 0.8 })
  const panel = look.panel ?? 'glass'
  for (const x of [-1.15, 1.15]) for (const z of [-2.7, 2.7]) g.add(block(0.6, 0.3, 0.7, std('#1b1e26'), [x, 0.15, z]))

  if (panel === 'solid') {
    g.add(block(W, H, D, shell, [0, Y + H / 2, 0], 0.14))
    for (let i = 0; i < 5; i++) g.add(block(0.03, 0.16, 3.6, dark, [W / 2 + 0.005, Y + 5.6 - i * 0.45, 0]))
  }
  else {
    const T = 0.16
    g.add(
      block(T, H, D, shell, [-W / 2 + T / 2, Y + H / 2, 0], 0.05),
      block(W, T, D, shell, [0, Y + T / 2, 0], 0.05),
      block(W, T, D, shell, [0, Y + H - T / 2, 0], 0.05),
      block(W, H, T, shell, [0, Y + H / 2, D / 2 - T / 2], 0.05),
      block(W, H, T, shell, [0, Y + H / 2, -D / 2 + T / 2], 0.05),
    )
    // board, cooler, memory, graphics card, power supply
    g.add(block(0.1, 5.4, 4.7, std('#1d3a30', { roughness: 0.7 }), [-1.32, Y + 5, -0.5]))
    g.add(block(0.5, 1.7, 1.7, std('#6b7285', { metalness: 0.7, roughness: 0.35 }), [-0.95, Y + 6, -0.7], 0.08))
    const cooler = fan(0.82, glow, on, fans)
    cooler.rotation.y = Math.PI / 2
    cooler.position.set(-0.66, Y + 6, -0.7)
    g.add(cooler)
    for (let i = 0; i < 4; i++)
      g.add(block(0.62, 2, 0.12, i % 2 && on ? lit(glow, 1.2) : std('#39414f'), [-0.95, Y + 6, 0.65 + i * 0.27]))
    const card = std('#2b303c', { metalness: 0.4, roughness: 0.4 })
    g.add(block(2, 0.85, 4.7, card, [-0.2, Y + 3.7, -0.6], 0.12))
    g.add(block(0.04, 0.12, 4.1, on ? lit(glow, 2) : std('#4b5263'), [0.82, Y + 3.95, -0.6]))
    for (let i = 0; i < 3; i++) {
      const f = fan(0.34, '#9aa3b5', false, fans)
      f.rotation.y = Math.PI / 2
      f.position.set(0.81, Y + 3.6, -2.1 + i * 1.5)
      g.add(f)
    }
    g.add(block(W - 0.4, 1.5, D - 0.5, std('#171a22', { roughness: 0.7 }), [0, Y + 0.95, 0]))
    if (panel === 'open') {
      g.add(
        cable([[0.3, Y + 4.1, 1.6], [1.1, Y + 4.3, 2.2], [0.9, Y + 2.7, 2.5], [0.3, Y + 1.7, 2.2]], '#e05252'),
        cable([[0.1, Y + 4.1, 1.7], [0.7, Y + 3.8, 2.7], [0.5, Y + 2.5, 2.8], [-0.1, Y + 1.7, 2.5]], '#e8b93c'),
        cable([[-1, Y + 5.2, 1.8], [-0.2, Y + 5.5, 2.4], [-0.4, Y + 3.6, 2.7], [-0.7, Y + 1.7, 2.7]], '#4aa3ff'),
      )
    }
    else {
      const glass = new THREE.MeshPhysicalMaterial({
        color: '#dbe9ff', transparent: true, opacity: 0.13, roughness: 0.04, metalness: 0, clearcoat: 1, depthWrite: false,
      })
      const pane = block(0.06, H - 0.3, D - 0.3, glass, [W / 2, Y + H / 2, 0])
      pane.castShadow = false
      g.add(pane)
      const edge = new THREE.LineSegments(
        new THREE.EdgesGeometry(pane.geometry), new THREE.LineBasicMaterial({ color: '#ffffff', transparent: true, opacity: 0.35 }))
      edge.position.copy(pane.position)
      g.add(edge)
    }
    if (on && look.glow) {
      const lamp = new THREE.PointLight(glow, 14, 7, 1.8)
      lamp.position.set(0.6, Y + 5.6, 1.2)
      g.add(lamp)
    }
  }
  // front fans, top vent, power light
  g.add(block(W - 0.6, H - 0.6, 0.06, dark, [0, Y + H / 2, D / 2 + 0.01], 0.03))
  for (let i = 0; i < 3; i++) {
    const f = fan(1.02, glow, on && !!look.glow, fans)
    f.position.set(0, Y + 1.65 + i * 2.45, D / 2 + 0.05)
    g.add(f)
  }
  for (let i = 0; i < 9; i++) g.add(block(W - 1.2, 0.03, 0.2, dark, [0, Y + H + 0.01, -2.4 + i * 0.42]))
  g.add(block(0.28, 0.05, 0.28, on ? lit(look.glow ? glow : '#6ee7a0', 2) : dark, [1.05, Y + H + 0.02, 2.8], 0.02))
  return { group: g, fans }
}

/** A desktop AI box: brushed metal with a foam front and back. */
function slab(look: Appearance, color: string, glow: string, on: boolean): Built {
  const g = new THREE.Group()
  g.add(block(5.6, 0.2, 5.6, std('#15171d'), [0, 0.1, 0]))
  g.add(block(6.2, 2.3, 6.2, std(color, { metalness: 0.75, roughness: 0.36 }), [0, 1.3, 0], 0.22))
  const c = document.createElement('canvas')
  c.width = 512
  c.height = 192
  const x = c.getContext('2d')!
  x.fillStyle = color
  x.fillRect(0, 0, 512, 192)
  let seed = 9
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647
  for (let i = 0; i < 900; i++) {
    const r = 3 + rnd() * 6
    x.fillStyle = `rgba(20,14,4,${0.3 + rnd() * 0.45})`
    x.beginPath()
    x.ellipse(rnd() * 512, rnd() * 192, r, r * (0.6 + rnd() * 0.4), rnd() * 3, 0, 7)
    x.fill()
  }
  const map = new THREE.CanvasTexture(c)
  map.colorSpace = THREE.SRGBColorSpace
  const foam = new THREE.MeshStandardMaterial({ map, bumpMap: map, bumpScale: 3, metalness: 0.5, roughness: 0.6 })
  for (const s of [1, -1]) g.add(block(5.2, 1.75, 0.08, foam, [0, 1.3, s * 3.09], 0.04))
  g.add(block(1.5, 0.03, 0.42, std('#6b5524', { metalness: 0.6 }), [0, 2.46, 0], 0.01))
  g.add(block(0.2, 0.05, 0.2, on ? lit(look.glow ? glow : '#ffe2a0', 1.6) : std('#333333'), [2.6, 2.46, 2.6], 0.02))
  return { group: g, fans: [] }
}

function laptop(look: Appearance, color: string, glow: string, on: boolean): Built {
  const g = new THREE.Group()
  const shell = std(color, { roughness: 0.4, metalness: 0.45 })
  g.add(block(7.8, 0.36, 5.2, shell, [0, 0.24, 0], 0.12))
  g.add(block(7, 0.02, 2.5, std('#07080b', { roughness: 0.9 }), [0, 0.425, -0.75]))
  const keyMat = on && look.glow ? std('#141820', { emissive: glow, emissiveIntensity: 0.55 }) : std('#22262f')
  const keys = new THREE.InstancedMesh(new THREE.BoxGeometry(0.5, 0.07, 0.46), keyMat, 48)
  const at = new THREE.Matrix4()
  for (let i = 0; i < 48; i++) keys.setMatrixAt(i, at.makeTranslation(-3.14 + (i % 12) * 0.571, 0.46, -1.65 + Math.floor(i / 12) * 0.6))
  g.add(keys)
  g.add(block(2.5, 0.02, 1.4, std('#12141a', { roughness: 0.3 }), [0, 0.425, 1.55]))
  // the lid leans back a little on its hinge
  const lid = new THREE.Group()
  lid.position.set(0, 0.4, -2.5)
  lid.rotation.x = -0.2
  lid.add(block(7.8, 5.1, 0.2, shell, [0, 2.6, 0], 0.09))
  const c = document.createElement('canvas')
  c.width = 640
  c.height = 400
  const x = c.getContext('2d')!
  x.fillStyle = on ? '#0d1524' : '#050608'
  x.fillRect(0, 0, 640, 400)
  if (on) {
    x.fillStyle = look.glow ? glow : '#8fb7ff'
    x.fillRect(48, 48, 210, 18)
    x.fillStyle = 'rgba(214,224,244,.6)'
    for (const [i, w] of [360, 300, 430, 250, 390, 180].entries()) x.fillRect(48, 104 + i * 40, w, 13)
    x.fillStyle = look.glow ? glow : '#8fb7ff'
    x.fillRect(240, 298, 14, 26)
  }
  const map = new THREE.CanvasTexture(c)
  map.colorSpace = THREE.SRGBColorSpace
  const face = new THREE.Mesh(new THREE.PlaneGeometry(7.2, 4.5), new THREE.MeshBasicMaterial({ map, toneMapped: false }))
  face.position.set(0, 2.62, 0.105)
  lid.add(face)
  g.add(lid)
  return { group: g, fans: [] }
}

function mini(look: Appearance, color: string, glow: string, on: boolean): Built {
  const g = new THREE.Group()
  const dark = std('#1a1d25')
  g.add(block(4.6, 1.7, 4.6, std(color, { metalness: 0.4 }), [0, 0.95, 0], 0.3))
  const ring = new THREE.Mesh(new THREE.TorusGeometry(1.2, 0.05, 8, 40), dark)
  ring.rotation.x = Math.PI / 2
  ring.position.y = 1.81
  g.add(ring, block(0.7, 0.3, 0.05, dark, [-1.4, 1, 2.3]), block(0.7, 0.3, 0.05, dark, [-0.4, 1, 2.3]))
  g.add(block(0.22, 0.22, 0.06, on ? lit(look.glow ? glow : '#6ee7a0', 2) : dark, [1.6, 1, 2.3], 0.03))
  return { group: g, fans: [] }
}

function rack(look: Appearance, color: string, glow: string, on: boolean): Built {
  const g = new THREE.Group()
  for (let i = 0; i < 3; i++) {
    const y = 0.9 + i * 1.7
    g.add(block(7.2, 1.5, 5.6, std(color, { metalness: 0.4 }), [0, y, 0], 0.08))
    for (let c = 0; c < 4; c++) g.add(block(1.1, 0.8, 0.06, std('#12141a'), [-2.7 + c * 1.3, y, 2.81], 0.03))
    g.add(block(0.18, 0.18, 0.06, on ? lit(look.glow ? glow : '#6ee7a0', 2) : std('#333333'), [2.6, y, 2.81]))
    g.add(block(0.18, 0.18, 0.06, on ? lit('#e8b93c', 1.6) : std('#333333'), [3.1, y, 2.81]))
  }
  return { group: g, fans: [] }
}

const MAKE = { tower, slab, laptop, mini, rack }

export function buildMachine(look: Appearance, on: boolean): Built {
  const model = (look.model && look.model in MAKE ? look.model : 'mini') as keyof typeof MAKE
  let color = look.color || HARDWARE[model].color
  // A machine that is off loses its color as well as its lights.
  if (!on) color = isLight(color) ? '#8b909b' : '#2a2d34'
  return MAKE[model](look, color, look.glow || '#6b7a99', on)
}

/** Free everything an object holds on the graphics card. */
export function dispose(root: THREE.Object3D, keep?: Set<THREE.Texture>) {
  root.traverse((o) => {
    const m = o as THREE.Mesh
    m.geometry?.dispose()
    for (const mat of m.material ? [m.material].flat() : []) {
      for (const v of Object.values(mat)) if (v instanceof THREE.Texture && !keep?.has(v)) v.dispose()
      mat.dispose()
    }
    if (o instanceof THREE.InstancedMesh) o.dispose()
  })
}
