// Lost in Description: the prompts, the parsers, and the size maths.
// A vision model describes an image from several angles; an image model paints
// it again from the words alone; the vision model then judges the likeness.

export const DESCRIBE_SYSTEM = `You are a master of looking. Someone who will never see this image is going to paint it again from your words alone, so everything that makes it look the way it does has to be in what you write.

Look at the image from several angles, then write the prompt. Reply in exactly this Markdown shape and nothing else:

# <an evocative title, 2 to 6 words>

## Subject
What is there: every important figure or object, how many, what they are doing, poses, expressions, clothing, where each sits (left, right, foreground, background).

## Composition
Framing and crop, camera height and angle, lens feel (wide, telephoto), distance, horizon line, where the eye goes first, empty space.

## Light
Where the light comes from, its quality (hard, soft, diffuse), time of day, shadows, highlights, glow.

## Color
The palette with specific color names, saturation, contrast, warm or cool, black and white if so.

## Medium and style
Photograph or artwork. For photos: era, film or digital, grain, focus and depth of field. For art: technique (oil, woodblock print, watercolor, 3D render), brushwork or line, flatness or depth, period.

## Texture and detail
Surfaces, patterns, small telling details, any visible text (quote it exactly).

## Mood
The feeling in a few words.

## Prompt
One dense paragraph of 120 to 200 words, present tense, written for a text-to-image model. Lead with the medium and the main subject, then composition, light, color, texture and mood. Keep the geometry: which way each subject faces, where it sits in the frame (left third, center, lower right), and how much of the frame it fills. Be concrete and visual. Do not name artists, real people, brands or famous works: describe what makes it look that way instead. Do not mention "the image" or "the original".`

export const JUDGE_SYSTEM = `You compare two images. Image B was painted by a model that never saw image A: it only read a written description of A. Judge how well B recreates A, the way a fair art teacher would.

Reply with JSON only, no code fence:
{"score": <0-100 likeness>, "kept": ["<what B got right>", ...], "lost": ["<what B got wrong or missed>", ...], "verdict": "<one witty, kind sentence>"}

Scoring: 90+ could pass for the same picture; 70s same scene and style with clear differences; 50s right idea, different execution; below 30 barely related. Give 2 to 4 items in each list, each under 12 words.`

export type LensKey = 'subject' | 'composition' | 'light' | 'color' | 'medium' | 'texture' | 'mood'

export const LENSES: LensKey[] = ['subject', 'composition', 'light', 'color', 'medium', 'texture', 'mood']

const HEADING_TO_LENS: [RegExp, LensKey | 'prompt'][] = [
  [/^subject/i, 'subject'],
  [/^composition/i, 'composition'],
  [/^light/i, 'light'],
  [/^colou?r/i, 'color'],
  [/^medium|^style/i, 'medium'],
  [/^texture|^detail/i, 'texture'],
  [/^mood/i, 'mood'],
  [/^prompt/i, 'prompt'],
]

export interface ParsedDescription {
  title: string
  lenses: Partial<Record<LensKey, string>>
  prompt: string
  /** Which section the text is in right now, while it streams. */
  current: LensKey | 'prompt' | 'title' | null
}

/** Split the describer's Markdown into title, lenses and prompt. Safe to call
 * on a half-streamed reply: unfinished sections come back as far as they got. */
export function parseDescription(md: string): ParsedDescription {
  const out: ParsedDescription = { title: '', lenses: {}, prompt: '', current: null }
  let key: LensKey | 'prompt' | null = null
  let buf: string[] = []
  const flush = () => {
    const text = buf.join('\n').trim()
    if (key === 'prompt') out.prompt = text
    else if (key) out.lenses[key] = text
    buf = []
  }
  for (const line of md.replace(/\r/g, '').split('\n')) {
    const h1 = line.match(/^#\s+(.+)/)
    const h2 = line.match(/^#{2,3}\s+(.+)/)
    if (h2) {
      flush()
      const name = h2[1].replace(/[*_:]/g, '').trim()
      key = HEADING_TO_LENS.find(([re]) => re.test(name))?.[1] ?? null
      out.current = key
      continue
    }
    if (h1 && !out.title) {
      out.title = h1[1].replace(/[*_#]/g, '').trim()
      out.current = 'title'
      continue
    }
    if (key) buf.push(line)
  }
  flush()
  // A model that skipped the headings still gave us words: paint from those.
  if (!out.prompt && !Object.keys(out.lenses).length && md.trim()) out.prompt = md.trim()
  return out
}

export interface JudgeResult {
  score: number | null
  kept: string[]
  lost: string[]
  verdict: string
}

export function parseJudge(text: string): JudgeResult {
  const m = text.match(/\{[\s\S]*\}/)
  try {
    const j = JSON.parse(m ? m[0] : text)
    const list = (v: unknown) => (Array.isArray(v) ? v.map(String).slice(0, 6) : [])
    const n = Number(j.score)
    return {
      score: Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : null,
      kept: list(j.kept),
      lost: list(j.lost),
      verdict: String(j.verdict ?? ''),
    }
  } catch {
    return { score: null, kept: [], lost: [], verdict: text.trim().slice(0, 300) }
  }
}

/** A size near one megapixel with the source's shape, in steps of 16 — what
 * diffusion models like — and inside the sides most of them accept. */
export function fitSize(w: number, h: number, area = 1024 * 1024, step = 16, lo = 512, hi = 1536) {
  if (!w || !h) return { width: 1024, height: 1024 }
  const r = Math.max(1 / 3, Math.min(3, w / h))
  const W = Math.sqrt(area * r)
  const H = W / r
  const snap = (v: number) => Math.max(lo, Math.min(hi, Math.round(v / step) * step))
  return { width: snap(W), height: snap(H) }
}

/** Shrink an image for the vision model: big enough to see detail, small
 * enough to keep the request light. Returns a JPEG data URI plus the size it
 * was before shrinking. */
export async function toVisionDataUri(blob: Blob, max = 1280): Promise<{ uri: string; width: number; height: number }> {
  const bmp = await createImageBitmap(blob)
  const { width, height } = bmp
  const scale = Math.min(1, max / Math.max(width, height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(width * scale)
  canvas.height = Math.round(height * scale)
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('Canvas is not available')
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height)
  bmp.close()
  return { uri: canvas.toDataURL('image/jpeg', 0.9), width, height }
}

/** Prefer the club's own vision model for describing, and Klein for painting. */
export function preferredDescriber(ids: string[]): string {
  return ids.find((i) => /qwen4/i.test(i)) || ids.find((i) => !i.includes(':')) || ids[0] || ''
}
export function preferredPainter(ids: string[]): string {
  return ids.find((i) => /klein/i.test(i)) || ids[0] || ''
}

export const assetIdFromUrl = (url: string) => url.match(/\/assets\/([^/?#]+)/)?.[1] || ''
