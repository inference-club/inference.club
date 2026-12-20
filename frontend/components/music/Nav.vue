<script setup lang="ts">
// The music area's four destinations. Sits under each music page's header;
// scrolls sideways on narrow phones instead of wrapping.
import { Disc3, Headphones, Library, Tags } from 'lucide-vue-next'

const { t } = useI18n()
const route = useRoute()
// All four always render: the server does not know the session, so hiding
// Library/Albums for guests made SSR and client disagree on which pill is
// active. Guests who open them get the sign-in gate.
const items = computed(() => [
  { to: '/dashboard/music', label: t('music.nav.listen'), icon: Headphones, exact: true },
  { to: '/dashboard/music/library', label: t('music.nav.library'), icon: Library, exact: false },
  { to: '/dashboard/music/albums', label: t('music.nav.albums'), icon: Disc3, exact: false, also: '/dashboard/music/album/' },
  { to: '/dashboard/music/tags', label: t('music.nav.vocabulary'), icon: Tags, exact: false, also: '/dashboard/music/tag/' },
])

const active = (to: string, exact: boolean, also?: string) =>
  exact
    ? route.path === to
    : route.path === to || route.path.startsWith(`${to}/`) || (!!also && route.path.startsWith(also))
</script>

<template>
  <nav class="overflow-x-auto" :aria-label="t('music.nav.label')">
    <div class="flex w-full min-w-max gap-1 rounded-full border bg-muted/40 p-1 sm:w-max">
      <NuxtLink
        v-for="it in items"
        :key="it.to"
        :to="it.to"
        class="flex flex-1 items-center justify-center gap-1.5 rounded-full px-2.5 py-1.5 text-sm font-medium whitespace-nowrap transition-colors sm:flex-initial sm:px-3"
        :class="active(it.to, it.exact, it.also)
          ? 'bg-background text-foreground shadow-sm'
          : 'text-muted-foreground hover:text-foreground'"
        :aria-current="active(it.to, it.exact, it.also) ? 'page' : undefined"
      >
        <component :is="it.icon" class="hidden size-4 sm:block" />
        {{ it.label }}
      </NuxtLink>
    </div>
  </nav>
</template>
