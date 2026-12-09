// Prompts and parsers for Artifacts (docs/prd/24-artifacts.md).
//
// Two jobs go to an LLM:
// 1. write one self-contained HTML page (a three.js scene, an SVG piece, a
//    canvas toy) — `htmlMessages` / `extractHtml`;
// 2. draft a whole article as Markdown with directive lines where media goes
//    — `draftMessages` / `parseDraft`.
//
// Both are plain chat completions so any LLM in the club can do them.

export type BlockType = 'text' | 'image' | 'video' | 'audio' | 'html'
export type HtmlAspect = '16/9' | '4/3' | '1/1' | '3/4' | 'tall'

export interface ArtifactBlock {
  id: string
  type: BlockType
  markdown?: string
  url?: string
  asset_id?: string
  poster?: string
  prompt?: string
  model?: string
  caption?: string
  alt?: string
  title?: string
  html?: string
  aspect?: HtmlAspect
  job_id?: string
}

export const newBlockId = () => Math.random().toString(36).slice(2, 10)

export const HTML_SYSTEM = `You are a world-class creative coder. You write a single, complete, self-contained HTML document that runs inside a sandboxed iframe.

Rules:
- Reply with the whole document in ONE \`\`\`html code block and nothing else: no explanation before or after.
- Start with <!doctype html>. Put all CSS in a <style> tag and all JavaScript in <script> tags.
- The page fills its frame: html, body { margin: 0; height: 100%; overflow: hidden } unless the piece is meant to scroll. It must look right at any size, from a 360px-wide phone to a full-screen desktop, and react to window resize.
- Libraries only as ES modules from https://esm.sh/ , for example:
  <script type="module">
  import * as THREE from 'https://esm.sh/three@0.170.0';
  import { OrbitControls } from 'https://esm.sh/three@0.170.0/examples/jsm/controls/OrbitControls.js';
  </script>
  Prefer plain JavaScript, SVG, canvas and CSS when no library is needed.
- No external images, fonts or data files. Draw everything with code.
- The frame is sandboxed: localStorage, sessionStorage, cookies, alert() and form submission are unavailable. Do not use them.
- Support mouse and touch. Animate with requestAnimationFrame.
- Make it beautiful: a deliberate color palette, good typography (system-ui), smooth motion, a dark background unless asked otherwise. If it is interactive, show a small, unobtrusive hint of the controls.
- Make it correct: no undefined variables, no missing imports. Think about the code before you write it.`

export const htmlMessages = (prompt: string, current?: string) => {
  const messages: { role: string; content: string }[] = [{ role: 'system', content: HTML_SYSTEM }]
  if (current?.trim()) {
    messages.push({
      role: 'user',
      content: `Here is the current page:\n\n\`\`\`html\n${current}\n\`\`\`\n\nChange it as follows, and reply with the complete updated document:\n${prompt}`,
    })
  } else {
    messages.push({ role: 'user', content: prompt })
  }
  return messages
}

/** The HTML document inside a model reply. Works on a partial (streaming)
 * reply too, so the code view can follow along. */
export const extractHtml = (reply: string): string => {
  const fence = reply.match(/```(?:html|HTML)?\s*\n([\s\S]*?)(?:```|$)/)
  let out = fence ? fence[1] : reply
  if (!fence) {
    const start = out.search(/<!doctype html|<html[\s>]/i)
    if (start > 0) out = out.slice(start)
  }
  return out.replace(/\s+$/, '')
}

/** Whether a finished reply looks like a usable page. */
export const looksLikeHtml = (html: string) => /<(html|body|script|svg|canvas|div|style)[\s>]/i.test(html)

export const DRAFT_SYSTEM = `You write articles for inference.club, a site where people make things with open AI models. Your article will be published with generated images, videos and live interactive HTML pieces placed where you ask for them.

Write in Markdown:
- Begin with "# " and the title, then one short italic line that sums the piece up.
- Use "## " section headings. Clear, warm, concrete prose; short paragraphs.
- Where a visual would help, put a directive ALONE on its own line, with a blank line before and after:
  ::image <a detailed prompt for an image model: subject, composition, style, lighting, colors>
  ::html <a detailed brief for an interactive HTML/JavaScript piece: what it shows, how the reader interacts, the look>
  ::video <a prompt for a short 5-second video clip: subject, motion, camera, style>
- Use the directives the brief allows, spread through the article. Never put a directive inside a paragraph or a list.
- Do not add a references section. Reply with the article only.`

export const draftMessages = (
  brief: string,
  opts: { images: number; html: number; video: number },
) => [
  { role: 'system', content: DRAFT_SYSTEM },
  {
    role: 'user',
    content:
      `${brief.trim()}\n\n` +
      `Use up to ${opts.images} ::image, ${opts.html} ::html and ${opts.video} ::video directives.` +
      (opts.video ? '' : ' Do not use ::video.') +
      (opts.html ? '' : ' Do not use ::html.'),
  },
]

const DIRECTIVE = /^\s*::\s*(image|html|video)\s*:?\s*(.+?)\s*$/i

/** Split a drafted article into a title and blocks. Media blocks carry their
 * prompt and no content yet; the editor fills them in. */
export const parseDraft = (md: string): { title: string; blocks: ArtifactBlock[] } => {
  const lines = md.replace(/\r\n/g, '\n').split('\n')
  let title = ''
  const blocks: ArtifactBlock[] = []
  let buf: string[] = []
  const flush = () => {
    const text = buf.join('\n').trim()
    if (text) blocks.push({ id: newBlockId(), type: 'text', markdown: text })
    buf = []
  }
  for (const line of lines) {
    if (!title && /^#\s+/.test(line)) {
      title = line.replace(/^#\s+/, '').trim()
      continue
    }
    const m = line.match(DIRECTIVE)
    if (m) {
      flush()
      const kind = m[1].toLowerCase() as 'image' | 'html' | 'video'
      const prompt = m[2].replace(/^["“]|["”]$/g, '').trim()
      blocks.push(
        kind === 'html'
          ? { id: newBlockId(), type: 'html', prompt, aspect: '16/9' }
          : { id: newBlockId(), type: kind, prompt },
      )
      continue
    }
    buf.push(line)
  }
  flush()
  return { title, blocks }
}

/** Pick a sensible default writer: Qwen first (it writes good three.js), then
 * any other local LLM. */
export const preferredWriter = (ids: string[]) =>
  ids.find((id) => /qwen-?4/i.test(id)) ||
  ids.find((id) => /qwen/i.test(id) && !id.includes(':')) ||
  ids.find((id) => !id.includes(':')) ||
  ids[0] ||
  ''

export const ASPECT_STYLE: Record<HtmlAspect, string> = {
  '16/9': 'aspect-ratio: 16 / 9',
  '4/3': 'aspect-ratio: 4 / 3',
  '1/1': 'aspect-ratio: 1 / 1',
  '3/4': 'aspect-ratio: 3 / 4',
  tall: 'height: min(80vh, 760px)',
}
