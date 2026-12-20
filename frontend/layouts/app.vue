<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { Button } from '@/components/ui/button'
import { Sun, Moon, Sparkles } from 'lucide-vue-next'
import { useTheme } from '@/composables/useTheme'
import { usePlayerStore } from '@/stores/player'
import { useAuth } from '@/composables/useAuth'
import { useAssistantStore } from '@/stores/assistant'

const { t } = useI18n()
const { isDark, toggleTheme } = useTheme()
const player = usePlayerStore()
const assistant = useAssistantStore()
const route = useRoute()
const { isAuthenticated, isAnonymous, ready } = useAuth()

// Page-level gating, declared per page via definePageMeta:
//   requireAuth: true   → any signed-in account (guests included) may enter;
//                         logged-out visitors get the JoinGate funnel.
//   requireMember: true → full members only; logged-out → JoinGate,
//                         guests → MemberOnlyGate (the upgrade prompt).
// The API enforces all of this too — this just turns broken 401 shells into an
// inviting sign-in surface, and (by rendering the gate *instead of* <slot/>)
// stops the page's owner-scoped fetches from firing for visitors who can't see
// the data anyway.
const meta = computed(() => route.meta as {
  requireAuth?: boolean
  requireMember?: boolean
  gateTitleKey?: string
  gateDescKey?: string
})

const isGated = computed(() => !!meta.value.requireAuth || !!meta.value.requireMember)

// 'none' → render the page. Otherwise show a gate (or a skeleton until the
// initial auth check resolves, so we never flash a gate at a logged-in user).
const gateMode = computed<'none' | 'skeleton' | 'auth' | 'member'>(() => {
  if (!isGated.value) return 'none'
  if (!ready.value) return 'skeleton'
  if (!isAuthenticated.value) return 'auth'
  if (meta.value.requireMember && isAnonymous.value) return 'member'
  return 'none'
})

const gateTitle = computed(() =>
  meta.value.gateTitleKey ? t(meta.value.gateTitleKey) : t('gate.defaultTitle'),
)
const gateDescription = computed(() =>
  meta.value.gateDescKey ? t(meta.value.gateDescKey) : t('gate.signInToUse'),
)
</script>

<template>
  <SidebarProvider>
    <AppSidebar />
    <SidebarInset class="min-w-0">
      <!-- 48px on phones (every pixel of a 375×667 screen counts), 64px from md. -->
      <header class="sticky top-0 z-30 flex h-12 shrink-0 items-center gap-2 border-b bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/80 transition-[width,height] ease-linear md:h-16 group-has-data-[collapsible=icon]/sidebar-wrapper:h-12">
        <div class="flex min-w-0 flex-1 items-center gap-1.5 px-2 sm:gap-2 sm:px-4">
          <SidebarTrigger class="-ml-1" />
          <Separator
            orientation="vertical"
            class="mr-1 data-[orientation=vertical]:h-4 sm:mr-2"
          />
          <DashboardBreadcrumbs />
          <!-- Right-aligned controls. The wrapper carries ml-auto because
               LanguagePicker's root is a renderless Reka <Popover> (no DOM
               node), so a class on it would be dropped. -->
          <div class="ml-auto flex shrink-0 items-center gap-1 sm:gap-2">
            <Button
              v-if="isAuthenticated"
              variant="outline"
              size="sm"
              class="gap-1.5"
              :title="`${t('assistant.open')} (⌘J)`"
              data-testid="assistant-open"
              @click="assistant.toggle()"
            >
              <Sparkles class="size-4 text-primary" />
              <span class="hidden sm:inline">{{ t('assistant.title') }}</span>
              <span class="sr-only sm:hidden">{{ t('assistant.open') }}</span>
            </Button>
            <LanguagePicker />
            <Button
              variant="ghost"
              size="icon"
              :title="isDark ? t('dashboard.switchToLight') : t('dashboard.switchToDark')"
              @click="toggleTheme"
            >
              <Sun v-if="isDark" class="h-5 w-5" />
              <Moon v-else class="h-5 w-5" />
              <span class="sr-only">{{ t('nav.toggleTheme') }}</span>
            </Button>
          </div>
        </div>
      </header>
      <!-- .dash-main: on phones the page's own px-3 is the gutter and
           main.css tightens the page rhythm (see "Phone density"). -->
      <div class="dash-main flex min-w-0 flex-1 flex-col gap-3 pb-2 sm:gap-4 sm:px-4 sm:pb-4">
        <div class="px-3 empty:hidden sm:px-0"><AnonymousBanner /></div>
        <div v-if="gateMode === 'none'" class="px-3 empty:hidden sm:px-0"><LoggedOutBanner /></div>
        <div v-if="gateMode !== 'none'" class="px-3 sm:px-0">
          <JoinGate
            v-if="gateMode === 'auth'"
            :title="gateTitle"
            :description="gateDescription"
          />
          <MemberOnlyGate
            v-else-if="gateMode === 'member'"
            :title="gateTitle"
            :description="t('gate.memberDescription')"
          />
          <div v-else class="space-y-4 pt-3">
            <div class="h-8 w-48 animate-pulse rounded bg-muted" />
            <div class="h-48 animate-pulse rounded-xl bg-muted" />
          </div>
        </div>
        <slot v-else />
      </div>
      <DashboardFooter />
      <!-- Spacers so the fixed player bar and the phone tab bar never cover
           page content. -->
      <div v-if="player.hasQueue" class="h-20 shrink-0" />
      <div class="h-(--tabbar-h) shrink-0" />
    </SidebarInset>
    <MobileTabBar />
    <GlobalPlayerBar />
    <ClientOnly><AssistantPanel v-if="isAuthenticated" /></ClientOnly>
  </SidebarProvider>
</template>
