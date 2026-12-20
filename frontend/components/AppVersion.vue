<script setup lang="ts">
// Small version chip for the footers, fed by GET /api/meta/: short hash and
// how long ago the build was deployed (e.g. "e4f7435 · 3 days ago"), plus the
// version on wider screens. Links to /changelog for the full picture.
// Fetches client-side on mount (non-blocking) and stays hidden until the
// metadata arrives.
const { t, locale } = useI18n()
const localePath = useLocalePath()
const { meta, load } = useAppMeta()
onMounted(load)

const version = computed(() => {
  const v = meta.value?.version
  if (!v) return ''
  return v === 'dev' || !/^\d/.test(v) ? v : `v${v}`
})

const age = computed(() => formatAge(deployedAt(meta.value), locale.value, 'short'))

// Badge only genuinely notable environments (home lab, staging, …). The
// "normal" cases — the public cloud and plain local dev — get no badge, so
// prod stays clean even before DEPLOY_ENV is explicitly set (defaults "local").
const showEnv = computed(() => {
  const env = meta.value?.env
  return !!env && !['cloud', 'local', ''].includes(env)
})

const title = computed(() => {
  if (!meta.value) return ''
  const { name, version: v, git_sha_full, git_sha, env } = meta.value
  const parts = [name, v, git_sha_full || git_sha, env].filter(Boolean).join(' · ')
  return `${parts}\n${t('version.viewChangelog')}`
})
</script>

<template>
  <NuxtLink
    v-if="meta"
    :to="localePath('/changelog')"
    :title="title"
    class="inline-flex min-w-0 max-w-full items-center gap-1 font-mono text-[11px] text-muted-foreground/70 transition-colors hover:text-primary"
  >
    <span class="hidden shrink-0 sm:inline">{{ version }}</span>
    <span v-if="meta.git_sha" class="hidden sm:inline" aria-hidden="true">·</span>
    <span v-if="meta.git_sha" class="shrink-0">{{ meta.git_sha }}</span>
    <span v-else class="shrink-0 sm:hidden">{{ version }}</span>
    <template v-if="age">
      <span aria-hidden="true">·</span>
      <span class="min-w-0 truncate">{{ age }}</span>
    </template>
    <span
      v-if="showEnv"
      class="shrink-0 rounded bg-muted px-1 py-0.5 uppercase tracking-wide"
    >{{ meta.env }}</span>
  </NuxtLink>
</template>
