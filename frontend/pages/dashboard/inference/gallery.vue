<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Images as ImagesIcon, Search, X } from 'lucide-vue-next'
import { useInferenceRequest } from '@/composables/useInferenceRequest'
import { useContentSharing } from '@/composables/useContentSharing'
import { usePagination } from '@/composables/usePagination'
import PaginationControls from '@/components/PaginationControls.vue'
import type { Collection, InferenceRequest } from '@/types'

definePageMeta({ layout: 'app' })

const { listAllInferenceRequests } = useInferenceRequest()
const { openList } = useImageLightbox()
const { listCollections } = useContentSharing()
const route = useRoute()
const router = useRouter()

const PAGE_SIZE = 24
const requests = ref<InferenceRequest[]>([])
const count = ref(0)
const loading = ref(false)
const error = ref<string | null>(null)

const search = ref('')
const activeSearch = ref('')

// ?collection=<slug> narrows the gallery to one of the viewer's collections
// (issue #16). Mirrored into the URL so a filtered view is linkable.
const collections = ref<Collection[]>([])
const collection = ref(typeof route.query.collection === 'string' ? route.query.collection : '')
const loadCollections = async () => {
  try {
    collections.value = await listCollections()
  } catch {
    collections.value = [] // anonymous / no collections: just hide the picker
  }
}

const pager = usePagination(computed(() => count.value), PAGE_SIZE)

const tiles = computed(() =>
  requests.value.flatMap((r) =>
    (r.image_urls ?? []).map((url) => ({
      url,
      id: String(r.id),
      prompt: r.prompt_preview || '',
      owner: r.github_login || r.owner || '',
    })),
  ),
)

// All image URLs on the current page for lightbox navigation.
const tileUrls = computed(() => tiles.value.map((t) => t.url))

const load = async () => {
  loading.value = true
  error.value = null
  try {
    const offset = (pager.currentPage.value - 1) * PAGE_SIZE
    const res = await listAllInferenceRequests(PAGE_SIZE, offset, {
      type: 'IMAGE',
      search: activeSearch.value || undefined,
      collection: collection.value || undefined,
    })
    requests.value = res.results
    count.value = res.count
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Failed to load gallery'
  } finally {
    loading.value = false
  }
}

const submitSearch = () => {
  activeSearch.value = search.value.trim()
  pager.currentPage.value = 1
}
const clearSearch = () => {
  search.value = ''
  submitSearch()
}

watch(collection, (slug) => {
  pager.currentPage.value = 1
  router.replace({ query: { ...route.query, collection: slug || undefined } })
})
watch([pager.currentPage, activeSearch, collection], load)
onMounted(() => {
  load()
  loadCollections()
})
</script>

<template>
  <div class="mx-auto w-full max-w-6xl px-3 sm:px-6 py-6">
    <div class="flex flex-wrap items-end justify-between gap-3 mb-6">
      <div>
        <h1 class="text-2xl font-semibold tracking-tight flex items-center gap-2">
          <ImagesIcon class="size-6" /> Gallery
        </h1>
        <p class="text-sm text-muted-foreground mt-1">
          Every image generated across the network{{ count ? ` — ${count.toLocaleString()} so far` : '' }}.
        </p>
      </div>

      <!-- Phones: the select takes a row of its own and the search field fills
           the next one; from sm up it is a single row again. -->
      <form class="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:flex-nowrap" @submit.prevent="submitSearch">
        <select
          v-if="collections.length"
          v-model="collection"
          aria-label="Filter by collection"
          class="h-9 w-full min-w-0 rounded-md border bg-background px-2 text-sm sm:w-auto sm:max-w-48"
        >
          <option value="">All collections</option>
          <option v-for="c in collections" :key="c.slug" :value="c.slug">{{ c.name }}</option>
        </select>
        <div class="relative min-w-0 flex-1 sm:flex-initial">
          <Search class="absolute left-2.5 top-1/2 -translate-y-1/2 size-4 text-muted-foreground" />
          <Input
            v-model="search"
            placeholder="Search prompts…"
            class="h-9 w-full pl-8 pr-8 text-sm sm:w-56"
          />
          <button
            v-if="search"
            type="button"
            class="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            @click="clearSearch"
          >
            <X class="size-4" />
          </button>
        </div>
        <Button type="submit" size="sm">Search</Button>
      </form>
    </div>

    <!-- Loading skeleton -->
    <div
      v-if="loading && tiles.length === 0"
      class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3"
    >
      <div v-for="i in 12" :key="i" class="aspect-square rounded-lg bg-muted animate-pulse" />
    </div>

    <div v-else-if="error" class="text-destructive text-center py-12">{{ error }}</div>

    <div
      v-else-if="tiles.length === 0"
      class="rounded-lg border bg-card p-12 text-center text-sm text-muted-foreground"
    >
      <template v-if="activeSearch">No images match "{{ activeSearch }}".</template>
      <template v-else-if="collection">No images in this collection yet.</template>
      <template v-else>No images have been generated on the network yet.</template>
    </div>

    <template v-else>
      <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
        <div
          v-for="(t, i) in tiles"
          :key="`${t.id}-${i}`"
          class="group relative aspect-square overflow-hidden rounded-lg border bg-muted"
        >
          <!-- Image area: click to open lightbox -->
          <button
            type="button"
            class="absolute inset-0 w-full h-full"
            @click="openList(tileUrls, i)"
          >
            <img
              :src="thumb(t.url, 640)"
              loading="lazy"
              class="size-full object-cover transition-transform duration-300 group-hover:scale-105"
            />
          </button>

          <!-- Prompt overlay: visible on hover, click text to go to the request detail page -->
          <div
            v-if="t.prompt"
            class="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/80 via-black/45 to-transparent p-2.5 pt-6 opacity-0 group-hover:opacity-100 transition-opacity duration-200"
          >
            <NuxtLink
              :to="`/dashboard/inference/requests/${t.id}`"
              class="block text-xs text-white/95 line-clamp-2 leading-snug hover:text-white hover:underline"
              @click.stop
            >
              {{ t.prompt }}
            </NuxtLink>
          </div>
        </div>
      </div>

      <PaginationControls
        v-if="pager.pageCount.value > 1"
        class="mt-6"
        :current-page="pager.currentPage.value"
        :current-page-size="pager.currentPageSize.value"
        :page-count="pager.pageCount.value"
        :visible-pages="pager.visiblePages.value"
        :is-first-page="pager.isFirstPage.value"
        :is-last-page="pager.isLastPage.value"
        :prev="pager.prev"
        :next="pager.next"
        :on-page-change="(page) => { pager.currentPage.value = page }"
      />
    </template>
  </div>
</template>
