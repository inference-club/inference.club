// Ask for a small preview instead of the original. Works on the gated media
// route (`?w=`) and on public-bucket URLs (through the preview route, which
// checks the same audience). Anything else, such as a blob, is left alone.
//
// Works for videos too: the preview is a still frame.
export function thumb(url: string | null | undefined, width: number): string {
  if (!url) return ''
  if (!/^https?:|^\//.test(url)) return url
  const gated = /\/api\/inference\/assets\/[^/?]+\/?(\?|$)/
  if (gated.test(url)) return `${url}${url.includes('?') ? '&' : '?'}w=${width}`
  const bucket = url.match(/^https:\/\/storage\.googleapis\.com\/[^/]+\/((?:input|output)_(?:image|video)\/[^?]+)/)
  if (bucket) {
    const base = useRuntimeConfig().public.apiBase as string
    return `${base}/api/inference/thumb/?key=${encodeURIComponent(decodeURIComponent(bucket[1]))}&w=${width}`
  }
  return url
}
