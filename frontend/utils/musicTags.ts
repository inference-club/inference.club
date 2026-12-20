// Music tags: lowercase `facet:value` labels on songs (backend music_tags.py).
// Helpers to split, display, link and order them consistently everywhere.

/** Facets the library presents, in display order (others follow, A–Z). */
export const KNOWN_FACETS = ['kind', 'family', 'style', 'region', 'instrument', 'mood', 'meter'] as const

/** Facets shown as "neighbours" of a track, most specific first. */
export const NEIGHBOUR_FACETS = ['style', 'family', 'instrument', 'meter', 'region', 'mood'] as const

export interface TagParts {
  facet: string
  value: string
}

export interface FacetValue {
  value: string
  tag: string
  count: number
}

export interface FacetCounts {
  scope: 'mine' | 'all'
  selected: string[]
  total: number
  total_seconds: number
  facets: Record<string, FacetValue[]>
}

export function splitTag(tag: string): TagParts {
  const i = tag.indexOf(':')
  return i < 0 ? { facet: '', value: tag } : { facet: tag.slice(0, i), value: tag.slice(i + 1) }
}

export function joinTag(facet: string, value: string): string {
  return `${facet}:${value}`
}

/** Canonical form, mirroring the server: lowercase, spaces folded to `-`. */
export function normalizeTag(raw: string): string | null {
  const tag = raw.trim().toLowerCase().split(/\s+/).filter(Boolean).join('-')
  const { facet, value } = splitTag(tag)
  if (!/^[a-z][a-z0-9_-]{0,23}$/.test(facet)) return null
  // "/" would split the tag's URL, so "meter:6/8" is stored as "meter:6-8".
  const v = value.replace(/\//g, '-').replace(/^-+|-+$/g, '')
  if (!v || tag.length > 64) return null
  return `${facet}:${v}`
}

const ACRONYMS = new Set(['usa', 'uk', 'uae', 'drc'])
const capitalize = (s: string) => (ACRONYMS.has(s) ? s.toUpperCase() : s ? s[0].toUpperCase() + s.slice(1) : s)

/** Human form of a tag value. Places and families are proper nouns
 * ("West African"), meters read as fractions ("6/8"), the rest as words. */
export function tagLabel(tagOrValue: string, facetHint?: string): string {
  const { facet, value } = tagOrValue.includes(':') && !facetHint
    ? splitTag(tagOrValue)
    : { facet: facetHint ?? '', value: tagOrValue }
  if (facet === 'meter') return value.replace(/-/g, '/')
  const words = value.split('-').filter(Boolean)
  if (facet === 'family' || facet === 'region') return words.map(capitalize).join(' ')
  if (facet === 'style' || facet === 'kind') return capitalize(words.join(' '))
  return words.join(' ')
}

/** Route of a tag's page. */
export function tagPath(tag: string): string {
  const { facet, value } = splitTag(tag)
  return `/dashboard/music/tag/${encodeURIComponent(facet)}/${encodeURIComponent(value)}`
}

/** Order facet names: known facets first, then the rest A–Z. */
export function orderFacets(facets: string[]): string[] {
  const known = KNOWN_FACETS.filter((f) => facets.includes(f)) as string[]
  return [...known, ...facets.filter((f) => !known.includes(f)).sort()]
}

/** Group a tag list by facet, facets in display order. */
export function groupTags(tags: string[] = []): Array<{ facet: string; tags: string[] }> {
  const by = new Map<string, string[]>()
  for (const t of tags) {
    const { facet } = splitTag(t)
    by.set(facet, [...(by.get(facet) ?? []), t])
  }
  return orderFacets([...by.keys()]).map((facet) => ({ facet, tags: by.get(facet)! }))
}

/** The one or two tags that say most about a track in a list row. */
export function headlineTags(tags: string[] = [], max = 2): string[] {
  const out: string[] = []
  for (const f of ['style', 'family', 'region', 'instrument']) {
    for (const t of tags) if (splitTag(t).facet === f && out.length < max && !out.includes(t)) out.push(t)
  }
  return out
}

/** Dot colour per facet, so a chip's kind reads at a glance in both themes. */
export const FACET_DOT: Record<string, string> = {
  kind: 'bg-slate-400',
  family: 'bg-orange-500',
  style: 'bg-rose-500',
  region: 'bg-sky-500',
  instrument: 'bg-emerald-500',
  mood: 'bg-violet-500',
  meter: 'bg-amber-500',
}
export const facetDot = (facet: string) => FACET_DOT[facet] ?? 'bg-muted-foreground'
