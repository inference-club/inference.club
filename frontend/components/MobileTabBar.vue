<script setup lang="ts">
// Phone navigation: a bottom tab bar for the places people go most — home,
// make something, watch, listen, their library — with the full sidebar still
// one tap away (header trigger, or "All tools" in the Create sheet). Below md
// the sidebar is an off-canvas drawer, so without this every hop was
// open-drawer → scroll a 17-item list → tap. The global player bar stacks on
// top of this bar via --tabbar-h (main.css), set while the bar is mounted.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  AudioLines, Box, Clapperboard, FolderOpen, Home, Image as ImageIcon, ImagePlay, Infinity as InfinityIcon,
  LayoutGrid, MessageSquare, Mic, Music, Plus, Video,
} from 'lucide-vue-next'
import type { Component } from 'vue'
import { useSidebar } from '@/components/ui/sidebar'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'

const { t } = useI18n()
const route = useRoute()
const localePath = useLocalePath()
const { setOpenMobile } = useSidebar()

interface Tab { key: string; labelKey: string; icon: Component; to?: string; match: string[] }
const TABS: Tab[] = [
  { key: 'home', labelKey: 'mobileNav.home', icon: Home, to: '/dashboard', match: [] },
  { key: 'videos', labelKey: 'mobileNav.videos', icon: Clapperboard, to: '/dashboard/watch', match: ['/dashboard/watch', '/dashboard/endless'] },
  { key: 'create', labelKey: 'mobileNav.create', icon: Plus, match: ['/dashboard/playground', '/dashboard/narrate', '/dashboard/reimagine'] },
  { key: 'music', labelKey: 'mobileNav.music', icon: Music, to: '/dashboard/music', match: ['/dashboard/music'] },
  { key: 'library', labelKey: 'mobileNav.library', icon: FolderOpen, to: '/dashboard/media', match: ['/dashboard/media', '/dashboard/inference'] },
]

// What "Create" offers, in the order people reach for them on a phone.
const CREATE: Array<{ labelKey: string; icon: Component; to: string }> = [
  { labelKey: 'dashboard.items.images', icon: ImageIcon, to: '/dashboard/playground/images' },
  { labelKey: 'dashboard.items.videoGeneration', icon: Video, to: '/dashboard/playground/videos' },
  { labelKey: 'dashboard.items.imageToVideo', icon: ImagePlay, to: '/dashboard/playground/image-to-video' },
  { labelKey: 'dashboard.items.endless', icon: InfinityIcon, to: '/dashboard/endless' },
  { labelKey: 'dashboard.items.musicGeneration', icon: Music, to: '/dashboard/playground/music' },
  { labelKey: 'dashboard.items.chat', icon: MessageSquare, to: '/dashboard/playground' },
  { labelKey: 'dashboard.items.narrate', icon: AudioLines, to: '/dashboard/narrate' },
  { labelKey: 'dashboard.items.textToSpeech', icon: Mic, to: '/dashboard/playground/speech' },
  { labelKey: 'dashboard.items.imageTo3d', icon: Box, to: '/dashboard/playground/model3d' },
]

// Match on the locale-free path. (localePath() on a prefix that is not a
// route of its own, like /dashboard/inference, makes the router warn on every
// render.) localePath('/dashboard') is '/fr/dashboard' under fr, so the
// locale prefix is whatever comes before '/dashboard'.
const localePrefix = computed(() => localePath('/dashboard').slice(0, -'/dashboard'.length))
const path = computed(() => {
  const p = route.path
  return localePrefix.value && p.startsWith(localePrefix.value) ? p.slice(localePrefix.value.length) || '/' : p
})
const isActive = (tab: Tab) => {
  if (tab.key === 'home') return path.value === '/dashboard'
  return tab.match.some((m) => path.value === m || path.value.startsWith(`${m}/`))
}

const createOpen = ref(false)
watch(() => route.fullPath, () => (createOpen.value = false))
const openAllTools = () => {
  createOpen.value = false
  setOpenMobile(true)
}

onMounted(() => document.documentElement.classList.add('has-tabbar'))
onBeforeUnmount(() => document.documentElement.classList.remove('has-tabbar'))
</script>

<template>
  <nav
    class="fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur supports-[backdrop-filter]:bg-background/85 md:hidden"
    :aria-label="t('mobileNav.label')"
    data-testid="mobile-tab-bar"
  >
    <ul class="mx-auto grid h-14 max-w-lg grid-cols-5">
      <li v-for="tab in TABS" :key="tab.key" class="min-w-0">
        <button
          v-if="!tab.to"
          type="button"
          class="flex h-full w-full flex-col items-center justify-center gap-0.5 text-2xs font-medium"
          :class="isActive(tab) || createOpen ? 'text-foreground' : 'text-muted-foreground'"
          :aria-expanded="createOpen"
          data-testid="mobile-tab-create"
          @click="createOpen = true"
        >
          <span class="flex size-7 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-sm">
            <component :is="tab.icon" class="size-4" />
          </span>
          <span class="max-w-full truncate">{{ t(tab.labelKey) }}</span>
        </button>
        <NuxtLink
          v-else
          :to="localePath(tab.to)"
          class="flex h-full w-full flex-col items-center justify-center gap-0.5 text-2xs font-medium transition-colors"
          :class="isActive(tab) ? 'text-foreground' : 'text-muted-foreground hover:text-foreground'"
          :aria-current="isActive(tab) ? 'page' : undefined"
          :data-testid="`mobile-tab-${tab.key}`"
        >
          <span class="flex h-7 w-10 items-center justify-center rounded-full transition-colors" :class="isActive(tab) ? 'bg-muted' : ''">
            <component :is="tab.icon" class="size-5" />
          </span>
          <span class="max-w-full truncate">{{ t(tab.labelKey) }}</span>
        </NuxtLink>
      </li>
    </ul>
  </nav>

  <Sheet v-model:open="createOpen">
    <SheetContent side="bottom" class="gap-3 rounded-t-2xl px-3 pt-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
      <SheetHeader class="p-0 px-1 text-left">
        <SheetTitle>{{ t('mobileNav.createTitle') }}</SheetTitle>
        <SheetDescription class="text-xs">{{ t('mobileNav.createDesc') }}</SheetDescription>
      </SheetHeader>
      <ul class="grid grid-cols-3 gap-2">
        <li v-for="item in CREATE" :key="item.to" class="min-w-0">
          <NuxtLink
            :to="localePath(item.to)"
            class="flex h-full min-h-18 flex-col items-center justify-center gap-1.5 rounded-xl border bg-card px-1 py-2.5 text-center text-xs font-medium transition-colors hover:bg-accent"
          >
            <component :is="item.icon" class="size-5 text-primary" />
            <span class="line-clamp-2 break-words leading-tight">{{ t(item.labelKey) }}</span>
          </NuxtLink>
        </li>
      </ul>
      <Button variant="outline" class="h-10 w-full gap-2" @click="openAllTools">
        <LayoutGrid class="size-4" /> {{ t('mobileNav.allTools') }}
      </Button>
    </SheetContent>
  </Sheet>
</template>
