// Build/version metadata from the backend (GET /api/meta/). Lets the UI show
// exactly which build it's talking to: version, commit hash, and how long ago
// it was built/deployed. Cached in shared state so the footer(s) fetch once.
// The values come from build_info.json, baked into the backend image by
// scripts/build_info.py (see backend/apps/core/build_info.py).

export interface AppMeta {
  name: string
  /** Latest v* tag, else calendar version of the commit (2026.12.20), else "dev". */
  version: string
  /** APP_VERSION from the deploy pipeline (image tag), "" when unset. */
  image_tag?: string
  /** Short (7-char) commit hash; "" when unknown. */
  git_sha: string
  git_sha_full?: string
  commit_date?: string | null
  commit_subject?: string
  branch?: string
  /** When CI built the image — used as the "deployed" time. */
  built_at?: string | null
  /** When the backend process started (fallback when there's no build time). */
  started_at?: string | null
  env: string
}

export interface ChangelogEntry {
  sha: string
  /** ISO 8601, UTC. */
  date: string
  subject: string
  /** Conventional-commit type (feat, fix, docs, …); "" when not conventional. */
  type: string
  scope: string
  breaking: boolean
  description: string
}

export interface Changelog {
  git_sha: string
  count: number
  total: number
  entries: ChangelogEntry[]
}

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 365 * 24 * 3600],
  ['month', 30 * 24 * 3600],
  ['week', 7 * 24 * 3600],
  ['day', 24 * 3600],
  ['hour', 3600],
  ['minute', 60],
]

/** "3 days ago" in the given locale; "" for a missing/invalid date. */
export function formatAge(
  iso: string | null | undefined,
  locale: string,
  style: Intl.RelativeTimeFormatStyle = 'long',
  now: number = Date.now(),
): string {
  if (!iso) return ''
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return ''
  const seconds = Math.round((then - now) / 1000)
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto', style })
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return rtf.format(Math.round(seconds / size), unit)
  }
  return rtf.format(0, 'minute')
}

/** The best "deployed" timestamp the backend knows: build time, else process start. */
export function deployedAt(meta: AppMeta | null | undefined): string | null {
  return meta?.built_at || meta?.started_at || null
}

export function useAppMeta() {
  const config = useRuntimeConfig()
  const meta = useState<AppMeta | null>('appMeta', () => null)

  const load = async (): Promise<AppMeta | null> => {
    if (meta.value) return meta.value
    try {
      meta.value = await $fetch<AppMeta>(`${config.public.apiBase}/api/meta/`)
    } catch {
      // Non-fatal: the version chip simply won't render.
    }
    return meta.value
  }

  const loadChangelog = (limit = 300) =>
    $fetch<Changelog>(`${config.public.apiBase}/api/meta/changelog/`, { query: { limit } })

  return { meta, load, loadChangelog }
}
