// The cartoon computers. Each model is data: solid boxes in isometric space with
// flat artwork on their faces. FleetIsoMachine draws whatever is listed here, so
// a new kind of machine is a new entry, not a new component.
//
// Space: x runs down-right, y runs down-left, z is up. You see three faces of
// a box: `top`, `front` (left on screen, art is w × h) and `side` (right on
// screen, art is d × h). Art coordinates start at that face's top-left corner.

export type HardwareModel = 'tower' | 'slab' | 'laptop' | 'mini' | 'rack' | 'picture'
export type PanelKind = 'glass' | 'open' | 'solid'

export interface Appearance {
  model?: HardwareModel
  color?: string
  panel?: PanelKind
  glow?: string
  label?: string
  caption?: string
  attached_to?: string
  picture_url?: string
}

/** `body`, `glow` and `ink` follow the machine's own look; anything else is a CSS color. */
export type Paint = string

export interface Art {
  t: 'rect' | 'circle' | 'path'
  x?: number; y?: number; w?: number; h?: number; r?: number
  d?: string
  fill?: Paint; stroke?: Paint; sw?: number; o?: number
}

export interface IsoBox {
  x: number; y: number; z: number; w: number; d: number; h: number
  fill?: Paint
  top?: Art[]; front?: Art[]; side?: Art[]
}

const rect = (x: number, y: number, w: number, h: number, fill: Paint, r = 0, o = 1): Art =>
  ({ t: 'rect', x, y, w, h, fill, r, o })
const ring = (x: number, y: number, r: number, stroke: Paint, sw = 1.6, fill: Paint = 'none', o = 1): Art =>
  ({ t: 'circle', x, y, r, stroke, sw, fill, o })
const line = (d: string, stroke: Paint, sw = 1, o = 1): Art =>
  ({ t: 'path', d, stroke, sw, fill: 'none', o })

const fan = (x: number, y: number, r: number, light: Paint): Art[] => [
  ring(x, y, r, light, 1.8, '#0b0d12'),
  line(`M${x - r * 0.7} ${y}h${r * 1.4}M${x} ${y - r * 0.7}v${r * 1.4}`, '#4b5263', 1.6),
  { t: 'circle', x, y, r: r * 0.24, fill: '#6b7285' },
]

/** What you see through (or past) a tower's side: board, cooler, memory, GPU. */
const insides = (glow: Paint): Art[] => [
  rect(4, 5, 60, 72, '#12141b', 2),
  rect(20, 9, 34, 42, '#22362f', 1.5),
  rect(22, 11, 5, 13, '#39414f', 1),
  ...fan(38, 23, 8.5, glow),
  ...[49, 51.6].map(x => rect(x, 13, 1.7, 21, glow, 0.6)),
  // graphics card
  rect(14, 41, 46, 11, '#3a4150', 1.6),
  rect(14, 41, 46, 2, glow, 1),
  ...fan(26, 47.6, 3.4, '#9aa3b5'),
  ...fan(37, 47.6, 3.4, '#9aa3b5'),
  ...fan(48, 47.6, 3.4, '#9aa3b5'),
  // power supply shroud
  rect(4, 62, 60, 15, '#1d212b', 1),
  line('M10 69h12', '#4b5263', 1.4),
]

function tower(look: Appearance): IsoBox[] {
  const glow: Paint = look.glow ? 'glow' : '#566074'
  const panel = look.panel ?? 'glass'
  const side: Art[] =
    panel === 'solid'
      ? [0, 1, 2, 3, 4].map(i => rect(16, 24 + i * 5, 36, 2, 'ink', 1, 0.35))
      : panel === 'glass'
        ? [
            ...insides(glow),
            rect(4, 5, 60, 72, 'glow', 2, 0.07),
            // reflections: this side has a pane in it
            { t: 'path', d: 'M10 77 34 5h13L23 77z', fill: '#ffffff', o: 0.13 },
            { t: 'path', d: 'M29 77 53 5h4L33 77z', fill: '#ffffff', o: 0.1 },
            { t: 'rect', x: 4, y: 5, w: 60, h: 72, r: 2, fill: 'none', stroke: '#ffffff', sw: 0.9, o: 0.4 },
          ]
        : [
            // no pane: the case's own edge, a deep shadow, parts in plain view
            rect(2.5, 3.5, 63, 75, '#05060a', 1),
            ...insides(glow),
            { t: 'path', d: 'M4 5h60v4H8v68H4z', fill: '#000000', o: 0.55 },
            line('M60 45c9 1 10 10 5 15s-6 11 2 16', '#e05252', 1.8),
            line('M60 49c6 2 6 9 1 14s-5 10 1 15', '#e8b93c', 1.8),
            line('M46 34c4 5 2 10-3 12', '#4aa3ff', 1.6),
          ]
  return [
    { x: 3, y: 4, z: 0, w: 6, d: 6, h: 3, fill: '#22252e' },
    { x: 25, y: 4, z: 0, w: 6, d: 6, h: 3, fill: '#22252e' },
    { x: 3, y: 58, z: 0, w: 6, d: 6, h: 3, fill: '#22252e' },
    { x: 25, y: 58, z: 0, w: 6, d: 6, h: 3, fill: '#22252e' },
    {
      x: 0, y: 0, z: 3, w: 34, d: 68, h: 82, fill: 'body',
      top: [rect(7, 12, 20, 40, 'ink', 2, 0.28), ...[0, 1, 2, 3, 4, 5].map(i => rect(9, 15 + i * 6, 16, 2, 'body', 1, 0.6)), { t: 'circle', x: 28, y: 62, r: 1.8, fill: glow }],
      front: [
        rect(4, 5, 26, 72, 'ink', 2, 0.42),
        ...fan(17, 18, 9.5, glow), ...fan(17, 41, 9.5, glow), ...fan(17, 64, 9.5, glow),
      ],
      side,
    },
  ]
}

function slab(look: Appearance): IsoBox[] {
  // A desktop AI box: metal-foam front, small enough to hold in one hand.
  const foam = (w: number): Art[] => {
    const out: Art[] = []
    for (let r = 0; r < 5; r++)
      for (let c = 0; c < Math.floor((w - 14) / 3.6); c++)
        out.push({ t: 'circle', x: 9 + c * 3.6 + (r % 2) * 1.8, y: 5 + r * 3.5, r: 1.15, fill: 'ink', o: 0.42 })
    return out
  }
  return [{
    x: 0, y: 0, z: 1, w: 62, d: 62, h: 24, fill: 'body',
    top: [
      { t: 'rect', x: 4, y: 4, w: 54, h: 54, r: 5, fill: 'none', stroke: 'ink', sw: 1, o: 0.3 },
      ...(look.glow ? [{ t: 'circle', x: 53, y: 53, r: 2, fill: 'glow' } as Art] : []),
    ],
    front: [rect(5, 2, 52, 20, 'ink', 2, 0.22), ...foam(62)],
    side: [rect(5, 2, 52, 20, 'ink', 2, 0.22), ...foam(62)],
  }]
}

function laptop(look: Appearance): IsoBox[] {
  const light: Paint = look.glow ? 'glow' : '#8d96a8'
  const keys: Art[] = []
  for (let r = 0; r < 4; r++)
    for (let c = 0; c < 11; c++) keys.push(rect(8 + c * 5.8, 9 + r * 5.4, 4.6, 4.2, look.glow ? 'glow' : '#0c0e13', 0.8, look.glow ? 0.75 : 0.8))
  return [
    // the lid stands at the back edge, facing you
    {
      x: 0, y: 0, z: 4, w: 78, d: 2.5, h: 52, fill: 'body',
      front: [
        rect(3, 3, 72, 45, '#0d1420', 1.5),
        rect(8, 9, 30, 3, light, 1, 0.9), rect(8, 16, 44, 2.4, '#c9d2e3', 1, 0.5),
        rect(8, 22, 38, 2.4, '#c9d2e3', 1, 0.5), rect(8, 28, 48, 2.4, '#c9d2e3', 1, 0.5),
        rect(8, 34, 22, 2.4, '#c9d2e3', 1, 0.5), rect(33, 33.4, 3, 4, light, 0.4),
      ],
    },
    {
      x: 0, y: 0, z: 0, w: 78, d: 52, h: 4.5, fill: 'body',
      top: [rect(5, 6, 68, 24, 'ink', 1.5, 0.4), ...keys, rect(27, 34, 24, 14, 'ink', 1.5, 0.25)],
    },
  ]
}

function mini(look: Appearance): IsoBox[] {
  return [{
    x: 0, y: 0, z: 1, w: 46, d: 46, h: 17, fill: 'body',
    top: [ring(23, 23, 12, 'ink', 1, 'none', 0.35)],
    front: [rect(6, 7, 7, 3, 'ink', 1, 0.6), rect(16, 7, 7, 3, 'ink', 1, 0.6), { t: 'circle', x: 39, y: 8.5, r: 1.8, fill: look.glow ? 'glow' : '#6ee7a0' }],
    side: [0, 1, 2].map(i => rect(9, 5 + i * 3.4, 28, 1.5, 'ink', 0.7, 0.35)),
  }]
}

function rack(look: Appearance): IsoBox[] {
  return [0, 1, 2].map(i => ({
    x: 0, y: 0, z: 1 + i * 17, w: 72, d: 56, h: 15, fill: 'body',
    front: [
      ...[0, 1, 2, 3].map(c => rect(5 + c * 13, 4, 11, 7.5, 'ink', 1, 0.5)),
      { t: 'circle', x: 62, y: 5.6, r: 1.6, fill: look.glow ? 'glow' : '#6ee7a0' } as Art,
      { t: 'circle', x: 67, y: 5.6, r: 1.6, fill: '#e8b93c' } as Art,
    ],
    side: [0, 1].map(r => rect(10, 4.5 + r * 4, 36, 1.6, 'ink', 0.7, 0.35)),
  }))
}

export const HARDWARE: Record<Exclude<HardwareModel, 'picture'>, {
  build: (look: Appearance) => IsoBox[]
  color: string
  /** Has a side you can see into. */
  panels?: boolean
}> = {
  tower: { build: tower, color: '#23262f', panels: true },
  slab: { build: slab, color: '#c9a24a' },
  laptop: { build: laptop, color: '#2b2e37' },
  mini: { build: mini, color: '#8d96a8' },
  rack: { build: rack, color: '#3a3f4b' },
}

/** What to draw for a machine nobody has dressed yet. */
export function guessLook(m: { arch?: string; gpu?: { model: string; unified?: boolean } | null }): Appearance {
  const gpu = m.gpu?.model ?? ''
  if (/laptop/i.test(gpu)) return { model: 'laptop' }
  if (m.gpu?.unified || /gb10|gb200|spark|apple/i.test(gpu)) return { model: 'slab' }
  return m.gpu ? { model: 'tower', panel: 'glass', glow: '#6ee7ff' } : { model: 'mini' }
}

// ---- drawing helpers -------------------------------------------------------

export const ISO_X = Math.cos(Math.PI / 6)
export const ISO_Y = 0.5

export const project = (x: number, y: number, z: number): [number, number] =>
  [(x - y) * ISO_X, (x + y) * ISO_Y - z]

/** Mix a hex color toward black (amount < 0) or white (amount > 0). */
export function shade(hex: string, amount: number): string {
  const n = Number.parseInt(hex.slice(1), 16)
  const to = amount < 0 ? 0 : 255
  const k = Math.abs(amount)
  const mix = (v: number) => Math.round(v + (to - v) * k)
  return `#${[n >> 16, (n >> 8) & 255, n & 255].map(v => mix(v).toString(16).padStart(2, '0')).join('')}`
}

export const isLight = (hex: string) => {
  const n = Number.parseInt(hex.slice(1), 16)
  return ((n >> 16) * 0.299 + ((n >> 8) & 255) * 0.587 + (n & 255) * 0.114) > 150
}
