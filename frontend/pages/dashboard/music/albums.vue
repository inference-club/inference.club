<script setup lang="ts">
// Albums and playlists. An album is a set made together (one generation
// batch, e.g. one family of the rhythm atlas); a playlist is put together by
// hand. Older, untyped collections that hold songs are listed last.

import { computed, onMounted, ref } from 'vue'
import { Disc3, FolderOpen, ListMusic, Loader2, Plus } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { Collection } from '@/types'
import { useMusicLibrary } from '@/composables/useMusicLibrary'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.music' })

const { t } = useI18n()
const { listAlbums, createPlaylist } = useMusicLibrary()

const all = ref<Collection[]>([])
const loading = ref(true)
const byName = (a: Collection, b: Collection) => a.name.localeCompare(b.name)
const withSongs = computed(() => all.value.filter((c) => (c.audio_count ?? 0) > 0))
const albums = computed(() => withSongs.value.filter((c) => c.kind === 'album').sort(byName))
const playlists = computed(() => all.value.filter((c) => c.kind === 'playlist').sort(byName))
const others = computed(() =>
  withSongs.value.filter((c) => !c.kind || c.kind === 'collection').sort(byName),
)

const newOpen = ref(false)
const newName = ref('')
const creating = ref(false)
const create = async () => {
  const name = newName.value.trim()
  if (!name) return
  creating.value = true
  try {
    const col = await createPlaylist(name)
    newOpen.value = false
    newName.value = ''
    await navigateTo(`/dashboard/music/album/${col.slug}`)
  } catch {
    toast.error(t('music.loadFailed'))
  } finally {
    creating.value = false
  }
}

onMounted(async () => {
  try {
    all.value = await listAlbums()
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="mx-auto w-full max-w-6xl space-y-8 px-3 py-6 sm:px-6">
    <div class="space-y-4">
      <DashboardPageHeader :title="t('music.nav.albums')" :description="t('music.albumsSubtitle')">
        <Button variant="outline" class="gap-2" data-testid="new-playlist" @click="newOpen = true">
          <Plus class="size-4" /> {{ t('music.newPlaylist') }}
        </Button>
      </DashboardPageHeader>
      <MusicNav />
    </div>

    <div v-if="loading" class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
      <div v-for="n in 5" :key="n" class="aspect-square animate-pulse rounded-lg bg-muted" />
    </div>

    <template v-else>
      <section id="albums" class="scroll-mt-20">
        <h2 class="mb-3 flex items-center gap-2 text-lg font-semibold">
          <Disc3 class="size-5" /> {{ t('music.albums') }}
          <span class="text-sm font-normal text-muted-foreground">{{ albums.length }}</span>
        </h2>
        <div v-if="albums.length" class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
          <MusicAlbumCard v-for="a in albums" :key="a.id" :album="a" />
        </div>
        <p v-else class="rounded-xl border px-4 py-6 text-sm text-muted-foreground">{{ t('music.noAlbums') }}</p>
      </section>

      <section id="playlists" class="scroll-mt-20">
        <h2 class="mb-3 flex items-center gap-2 text-lg font-semibold">
          <ListMusic class="size-5" /> {{ t('music.playlists') }}
          <span class="text-sm font-normal text-muted-foreground">{{ playlists.length }}</span>
        </h2>
        <div v-if="playlists.length" class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
          <MusicAlbumCard v-for="p in playlists" :key="p.id" :album="p" />
        </div>
        <p v-else class="rounded-xl border px-4 py-6 text-sm text-muted-foreground">{{ t('music.noPlaylists') }}</p>
      </section>

      <section v-if="others.length" id="collections" class="scroll-mt-20">
        <h2 class="mb-1 flex items-center gap-2 text-lg font-semibold">
          <FolderOpen class="size-5" /> {{ t('music.otherCollections') }}
        </h2>
        <p class="mb-3 text-sm text-muted-foreground">{{ t('music.otherCollectionsHint') }}</p>
        <div class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
          <MusicAlbumCard v-for="c in others" :key="c.id" :album="c" />
        </div>
      </section>
    </template>

    <Dialog v-model:open="newOpen">
      <DialogContent class="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{{ t('music.newPlaylist') }}</DialogTitle>
          <DialogDescription>{{ t('music.newPlaylistHint') }}</DialogDescription>
        </DialogHeader>
        <form class="space-y-4" @submit.prevent="create">
          <Input v-model="newName" maxlength="120" :placeholder="t('music.playlistName')" :aria-label="t('music.playlistName')" autofocus />
          <DialogFooter>
            <Button type="button" variant="outline" @click="newOpen = false">{{ t('common.cancel') }}</Button>
            <Button type="submit" class="gap-2" :disabled="creating || !newName.trim()">
              <Loader2 v-if="creating" class="size-4 animate-spin" />
              {{ t('music.create') }}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  </div>
</template>
