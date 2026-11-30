// Shared types and maths for the Audio Effects page (pedalboard on the API).
// The backend's GET /v1/audio/effects is the source of truth for effect
// types, their knobs and the preset library; this file only knows how to
// draw them: knob scaling, an approximate frequency response for the EQ
// curve, and a "signal signature" — a test tone pushed through a JS
// approximation of the chain so every preset card has its own picture.

export type ParamKind = 'number' | 'enum'

export interface EffectParam {
  key: string
  label: string
  kind: ParamKind
  min?: number
  max?: number
  step?: number
  default: number | string
  unit?: string
  scale?: 'linear' | 'log'
  options?: string[]
}

export interface EffectType {
  type: string
  label: string
  group: string
  summary: string
  engine: string
  params: EffectParam[]
}

export interface Stage {
  type: string
  params: Record<string, number | string>
  bypass?: boolean
}

export interface Preset {
  slug: string
  name: string
  category: string
  description: string
  tags: string[]
  chain: Stage[]
  match_loudness: boolean
}

export interface SampleClip {
  public_id: string
  title: string
  text: string
  model: string
  type: string
  seconds: number | null
  voice: string
  language: string
  audio_url: string
}

export interface EffectsCatalog {
  effects: EffectType[]
  groups: string[]
  categories: { key: string; label: string }[]
  presets: Preset[]
  samples: SampleClip[]
  limits: { max_source_seconds: number; max_stages: number }
}

// One colour per effect group, used for pedals, chips and signature dots.
// Tailwind classes kept literal so the compiler sees them.
export const GROUP_STYLE: Record<string, { dot: string; pedal: string; text: string; hex: string }> = {
  filter: { dot: 'bg-sky-500', pedal: 'from-sky-500/15 to-sky-500/5 border-sky-500/30', text: 'text-sky-600 dark:text-sky-400', hex: '#0ea5e9' },
  eq: { dot: 'bg-cyan-500', pedal: 'from-cyan-500/15 to-cyan-500/5 border-cyan-500/30', text: 'text-cyan-600 dark:text-cyan-400', hex: '#06b6d4' },
  dynamics: { dot: 'bg-emerald-500', pedal: 'from-emerald-500/15 to-emerald-500/5 border-emerald-500/30', text: 'text-emerald-600 dark:text-emerald-400', hex: '#10b981' },
  drive: { dot: 'bg-orange-500', pedal: 'from-orange-500/15 to-orange-500/5 border-orange-500/30', text: 'text-orange-600 dark:text-orange-400', hex: '#f97316' },
  lofi: { dot: 'bg-amber-500', pedal: 'from-amber-500/15 to-amber-500/5 border-amber-500/30', text: 'text-amber-600 dark:text-amber-400', hex: '#f59e0b' },
  modulation: { dot: 'bg-fuchsia-500', pedal: 'from-fuchsia-500/15 to-fuchsia-500/5 border-fuchsia-500/30', text: 'text-fuchsia-600 dark:text-fuchsia-400', hex: '#d946ef' },
  space: { dot: 'bg-violet-500', pedal: 'from-violet-500/15 to-violet-500/5 border-violet-500/30', text: 'text-violet-600 dark:text-violet-400', hex: '#8b5cf6' },
  pitch: { dot: 'bg-rose-500', pedal: 'from-rose-500/15 to-rose-500/5 border-rose-500/30', text: 'text-rose-600 dark:text-rose-400', hex: '#f43f5e' },
  texture: { dot: 'bg-stone-500', pedal: 'from-stone-500/15 to-stone-500/5 border-stone-500/30', text: 'text-stone-600 dark:text-stone-400', hex: '#78716c' },
  utility: { dot: 'bg-slate-400', pedal: 'from-slate-500/10 to-slate-500/5 border-slate-500/25', text: 'text-slate-600 dark:text-slate-400', hex: '#94a3b8' },
}
export const groupStyle = (g: string) => GROUP_STYLE[g] ?? GROUP_STYLE.utility

export const cloneChain = (chain: Stage[]): Stage[] =>
  chain.map((s) => ({ type: s.type, params: { ...s.params }, bypass: !!s.bypass }))

/** A stage with every knob at its default. */
export const defaultStage = (fx: EffectType): Stage => ({
  type: fx.type,
  params: Object.fromEntries(fx.params.map((p) => [p.key, p.default])),
  bypass: false,
})

// --- knob scaling ---------------------------------------------------------

/** Value → 0..1 position on the knob. */
export const toUnit = (p: EffectParam, v: number) => {
  const lo = p.min ?? 0
  const hi = p.max ?? 1
  if (p.scale === 'log' && lo > 0) return Math.log(v / lo) / Math.log(hi / lo)
  return (v - lo) / (hi - lo || 1)
}

/** 0..1 knob position → value, snapped to the step. */
export const fromUnit = (p: EffectParam, u: number) => {
  const lo = p.min ?? 0
  const hi = p.max ?? 1
  const c = Math.min(1, Math.max(0, u))
  let v = p.scale === 'log' && lo > 0 ? lo * Math.pow(hi / lo, c) : lo + c * (hi - lo)
  const step = p.step || 0
  if (step > 0) v = Math.round(v / step) * step
  const decimals = step > 0 ? Math.max(0, Math.min(4, Math.ceil(-Math.log10(step)))) : 3
  return Math.min(hi, Math.max(lo, Number(v.toFixed(decimals))))
}

export const formatValue = (p: EffectParam, v: number | string) => {
  if (typeof v === 'string') return v
  const unit = p.unit || ''
  if (unit === 'Hz' && v >= 1000) return `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)} kHz`
  if (unit === 's' && v < 1) return `${Math.round(v * 1000)} ms`
  const abs = Math.abs(v)
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2
  const n = Number(v.toFixed(digits))
  const sign = unit === 'dB' && n > 0 ? '+' : ''
  return `${sign}${n}${unit && unit !== '×' ? ` ${unit}` : unit}`
}

// --- frequency response (approximate) ---------------------------------------

const FS = 44100

function biquadMag(type: 'peak' | 'low_shelf' | 'high_shelf', f0: number, gainDb: number, q: number, f: number) {
  // RBJ cookbook coefficients, magnitude at f.
  const A = Math.pow(10, gainDb / 40)
  const w0 = (2 * Math.PI * f0) / FS
  const alpha = Math.sin(w0) / (2 * q)
  const cos = Math.cos(w0)
  let b0, b1, b2, a0, a1, a2
  if (type === 'peak') {
    b0 = 1 + alpha * A; b1 = -2 * cos; b2 = 1 - alpha * A
    a0 = 1 + alpha / A; a1 = -2 * cos; a2 = 1 - alpha / A
  } else {
    const s = 2 * Math.sqrt(A) * alpha
    if (type === 'low_shelf') {
      b0 = A * ((A + 1) - (A - 1) * cos + s); b1 = 2 * A * ((A - 1) - (A + 1) * cos); b2 = A * ((A + 1) - (A - 1) * cos - s)
      a0 = (A + 1) + (A - 1) * cos + s; a1 = -2 * ((A - 1) + (A + 1) * cos); a2 = (A + 1) + (A - 1) * cos - s
    } else {
      b0 = A * ((A + 1) + (A - 1) * cos + s); b1 = -2 * A * ((A - 1) + (A + 1) * cos); b2 = A * ((A + 1) + (A - 1) * cos - s)
      a0 = (A + 1) - (A - 1) * cos + s; a1 = 2 * ((A - 1) - (A + 1) * cos); a2 = (A + 1) - (A - 1) * cos - s
    }
  }
  const w = (2 * Math.PI * f) / FS
  const re = (c0: number, c1: number, c2: number) => c0 + c1 * Math.cos(w) + c2 * Math.cos(2 * w)
  const im = (c1: number, c2: number) => -(c1 * Math.sin(w) + c2 * Math.sin(2 * w))
  const num = Math.hypot(re(b0, b1, b2), im(b1, b2))
  const den = Math.hypot(re(a0, a1, a2), im(a1, a2))
  return num / den
}

/** dB response of one stage at frequency f, or 0 for stages that are not EQ. */
function stageDb(s: Stage, f: number): number {
  const p = s.params as Record<string, number & string>
  const lp1 = (fc: number) => 1 / Math.sqrt(1 + (f / fc) ** 2)
  const hp1 = (fc: number) => 1 / Math.sqrt(1 + (fc / f) ** 2)
  const db = (m: number) => 20 * Math.log10(Math.max(m, 1e-5))
  switch (s.type) {
    case 'highpass': return db(hp1(p.cutoff_frequency_hz))
    case 'lowpass': return db(lp1(p.cutoff_frequency_hz))
    case 'peak': case 'low_shelf': case 'high_shelf':
      return db(biquadMag(s.type, p.cutoff_frequency_hz, p.gain_db, p.q, f))
    case 'ladder': {
      const fc = p.cutoff_hz
      const poles = String(p.mode).endsWith('24') ? 4 : 2
      const reso = 1 + 6 * Number(p.resonance) * Math.exp(-(Math.log(f / fc) ** 2) / 0.02)
      const mode = String(p.mode).slice(0, 3)
      const base = mode === 'LPF' ? lp1(fc) ** poles : mode === 'HPF' ? hp1(fc) ** poles : (lp1(fc) * hp1(fc)) ** (poles / 2) * 2
      return db(base * reso)
    }
    case 'downsample': return f > Number(p.target_sample_rate) / 2 ? -60 : 0
    case 'gsm': return f < 200 || f > 3700 ? -40 : 0
    case 'gain': return Number(p.gain_db)
    default: return 0
  }
}

export const FREQS = Array.from({ length: 64 }, (_, i) => 20 * Math.pow(1000, i / 63)) // 20 Hz–20 kHz

export function chainResponse(chain: Stage[]): number[] {
  const active = chain.filter((s) => !s.bypass)
  return FREQS.map((f) => active.reduce((acc, s) => acc + stageDb(s, f), 0))
}

export const hasEq = (chain: Stage[]) =>
  chain.some((s) => !s.bypass && ['highpass', 'lowpass', 'peak', 'low_shelf', 'high_shelf', 'ladder', 'downsample', 'gsm'].includes(s.type))

// --- signal signature ---------------------------------------------------------

/** A short test "syllable" pushed through rough stand-ins for each stage. Only
 *  for drawing: the real audio is always rendered by pedalboard. */
export function signature(chain: Stage[], n = 220): number[] {
  const active = chain.filter((s) => !s.bypass)
  let freq = 6 // cycles across the drawing
  let len = 0.55 // fraction of the drawing the dry sound fills
  for (const s of active) {
    const p = s.params as Record<string, number>
    if (s.type === 'pitch') freq *= Math.pow(2, p.semitones / 12)
    if (s.type === 'speed') { freq *= p.rate; len /= p.rate }
    if (s.type === 'stretch') len /= p.rate
  }
  len = Math.min(0.85, len)
  let x = Array.from({ length: n }, (_, i) => {
    const t = i / n
    if (t > len) return 0
    const env = Math.sin((Math.PI * t) / len) ** 0.7
    return env * (0.75 * Math.sin(2 * Math.PI * freq * t) + 0.25 * Math.sin(2 * Math.PI * freq * 2.7 * t))
  })
  for (const s of active) {
    const p = s.params as Record<string, number & string>
    switch (s.type) {
      case 'distortion': { const g = Math.pow(10, Number(p.drive_db) / 20); x = x.map((v) => Math.tanh(v * g) / Math.tanh(g * 0.75 || 1)); break }
      case 'clipping': { const c = Math.pow(10, Number(p.threshold_db) / 20); x = x.map((v) => Math.max(-c, Math.min(c, v)) / c * 0.8); break }
      case 'bitcrush': { const lv = Math.max(1, Math.pow(2, Number(p.bit_depth)) / 64); x = x.map((v) => Math.round(v * lv) / lv); break }
      case 'downsample': { const hold = Math.max(1, Math.round(16000 / Number(p.target_sample_rate) * 1.5)); x = x.map((_, i) => x[i - (i % hold)]); break }
      case 'ring_mod': { const m = Number(p.mix); x = x.map((v, i) => v * (1 - m) + v * Math.sin(2 * Math.PI * (Number(p.frequency_hz) / 8) * (i / n)) * m); break }
      case 'tremolo': {
        const d = Number(p.depth)
        x = x.map((v, i) => {
          const ph = Math.sin(2 * Math.PI * Math.min(Number(p.rate_hz), 16) * 0.6 * (i / n))
          const lfo = p.shape === 'square' ? Math.sign(ph) : ph
          return v * (1 - d * (0.5 + 0.5 * lfo))
        })
        break
      }
      case 'delay': {
        const gap = Math.round(Math.min(0.35, Math.max(0.05, Number(p.delay_seconds) * 0.4)) * n)
        const out = x.slice()
        let g = Number(p.mix)
        for (let k = 1; k < 6 && g > 0.03; k++) {
          for (let i = 0; i + k * gap < n; i++) out[i + k * gap] += x[i] * g
          g *= Math.max(Number(p.feedback), 0.001)
        }
        x = out
        break
      }
      case 'reverb': case 'convolution': {
        const size = s.type === 'reverb' ? Number(p.room_size) : 0.6
        const wet = s.type === 'reverb' ? Number(p.wet_level) : Number(p.mix)
        const decay = 0.9 + 0.095 * size
        let acc = 0
        let seed = 7
        const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 2 - 1
        x = x.map((v) => { acc = acc * decay + Math.abs(v) * 0.12; return v + rnd() * acc * wet * 1.6 })
        break
      }
      case 'chorus': case 'phaser': {
        const m = Number(p.mix) * 0.6
        x = x.map((v, i) => v + (x[Math.max(0, i - 3)] ?? 0) * m * Math.sin(i / 9))
        break
      }
      case 'noise': { let seed = 11; const lv = Math.pow(10, Number(p.level_db) / 20) * 6; x = x.map((v) => v + (((seed = (seed * 48271) % 2147483647) / 2147483647) * 2 - 1) * lv); break }
      case 'squelch': { let seed = 5; const k = Math.round(n * 0.06); x = x.map((v, i) => (i < k || i > n * len + 4 && i < n * len + 4 + k ? v + (((seed = (seed * 48271) % 2147483647) / 2147483647) * 2 - 1) * 0.5 : v)); break }
      case 'reverse': x = x.slice().reverse(); break
      case 'gate': x = x.map((v) => (Math.abs(v) < 0.04 ? 0 : v)); break
      case 'compressor': case 'limiter': { const r = s.type === 'limiter' ? 6 : Number(p.ratio); x = x.map((v) => Math.sign(v) * Math.pow(Math.abs(v), 1 / Math.min(1 + r / 3, 3))); break }
    }
  }
  const peak = Math.max(...x.map(Math.abs), 1e-6)
  return x.map((v) => v / peak)
}

export const presetsByCategory = (presets: Preset[], categories: { key: string }[]) =>
  categories.map((c) => ({ ...c, presets: presets.filter((p) => p.category === c.key) }))

/** Peaks (0..1, `bins` long) from encoded audio, for drawing a waveform. */
export async function peaksFromBlob(blob: Blob, bins = 480): Promise<{ peaks: number[]; seconds: number }> {
  const AC = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
  const ctx = new AC()
  try {
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer())
    const ch = buf.getChannelData(0)
    const step = ch.length / bins
    const peaks: number[] = []
    for (let b = 0; b < bins; b++) {
      let m = 0
      const end = Math.min(ch.length, Math.floor((b + 1) * step))
      for (let i = Math.floor(b * step); i < end; i++) { const v = Math.abs(ch[i]); if (v > m) m = v }
      peaks.push(m)
    }
    const top = Math.max(...peaks, 1e-6)
    return { peaks: peaks.map((v) => v / top), seconds: buf.duration }
  } finally {
    ctx.close().catch(() => {})
  }
}
