// Shared, app-wide image lightbox. A single <ImageLightbox /> is mounted in
// app.vue; anywhere can call open(url) or openList(urls, index) to view images.
// Pass `details` (one per picture) to give the lightbox a panel that says how
// each picture was made.

export interface LightboxDetails {
  title?: string
  prompt?: string
  /** Short facts shown under the prompt: model, seed, GPU, time. */
  facts?: Array<{ label: string; value: string }>
}

export function useImageLightbox() {
  const current = useState<string | null>('image-lightbox', () => null)
  const list = useState<string[]>('image-lightbox-list', () => [])
  const index = useState<number>('image-lightbox-index', () => 0)
  const details = useState<LightboxDetails[]>('image-lightbox-details', () => [])

  const open = (url?: string | null, about?: LightboxDetails) => {
    if (url) {
      list.value = []
      index.value = 0
      details.value = about ? [about] : []
      current.value = url
    }
  }

  const openList = (urls: string[], startIndex = 0, about: LightboxDetails[] = []) => {
    if (urls.length === 0) return
    list.value = urls
    index.value = startIndex
    details.value = about
    current.value = urls[startIndex]
  }

  const prev = () => {
    if (list.value.length < 2) return
    index.value = (index.value - 1 + list.value.length) % list.value.length
    current.value = list.value[index.value]
  }

  const next = () => {
    if (list.value.length < 2) return
    index.value = (index.value + 1) % list.value.length
    current.value = list.value[index.value]
  }

  const close = () => {
    current.value = null
    list.value = []
    index.value = 0
    details.value = []
  }

  const hasNav = computed(() => list.value.length > 1)
  const about = computed<LightboxDetails | null>(() => details.value[index.value] ?? null)
  const isOpen = computed(() => current.value !== null)

  return { current, list, index, open, openList, prev, next, close, hasNav, about, isOpen }
}
