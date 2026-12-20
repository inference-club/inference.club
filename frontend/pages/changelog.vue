<script setup lang="ts">
// Public "what am I looking at?" page: the running build (version, full
// commit hash, commit + deploy times, environment) and the changelog baked
// into the backend image by scripts/build_info.py, grouped by day and
// filterable by conventional-commit type.
import { Check, Copy } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { deployedAt, formatAge, useAppMeta, type ChangelogEntry } from '@/composables/useAppMeta'

definePageMeta({ layout: 'default' })

const { t, locale } = useI18n()

useHead(() => ({
  title: `${t('changelog.title')} · inference.club`,
  meta: [{ name: 'description', content: t('changelog.metaDescription') }],
}))

const { meta, load, loadChangelog } = useAppMeta()
const entries = ref<ChangelogEntry[]>([])
const loading = ref(true)
const error = ref(false)

onMounted(async () => {
  try {
    const [, log] = await Promise.all([load(), loadChangelog(300)])
    entries.value = log.entries
    if (!meta.value) error.value = true
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
})

// ---- build facts -------------------------------------------------------
const fmtDateTime = (iso: string | null | undefined) => {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }).format(d)
}

const deployed = computed(() => deployedAt(meta.value))
// Without build metadata the only timestamp is when the server process
// started — label it honestly rather than calling it a deploy.
const deployedLabel = computed(() =>
  meta.value?.built_at ? t('changelog.deployed') : t('changelog.started'),
)

const version = computed(() => {
  const v = meta.value?.version ?? ''
  return /^\d/.test(v) ? `v${v}` : v
})

const copied = ref(false)
const copySha = async () => {
  const sha = meta.value?.git_sha_full || meta.value?.git_sha
  if (!sha) return
  try {
    await navigator.clipboard.writeText(sha)
    copied.value = true
    setTimeout(() => (copied.value = false), 1500)
  } catch {
    // Clipboard blocked (insecure context): the hash is selectable anyway.
  }
}

// ---- changelog ---------------------------------------------------------
const KNOWN_TYPES = ['feat', 'fix', 'perf', 'refactor', 'docs', 'test', 'ci', 'chore', 'style'] as const
const typeKey = (e: ChangelogEntry) => ((KNOWN_TYPES as readonly string[]).includes(e.type) ? e.type : 'other')

const typeCounts = computed(() => {
  const counts: Record<string, number> = {}
  for (const e of entries.value) counts[typeKey(e)] = (counts[typeKey(e)] ?? 0) + 1
  return [...KNOWN_TYPES, 'other']
    .filter((k) => counts[k])
    .map((k) => ({ key: k, count: counts[k]! }))
})

const activeType = ref<string | null>(null)
const filtered = computed(() =>
  activeType.value ? entries.value.filter((e) => typeKey(e) === activeType.value) : entries.value,
)

// Group by the viewer's local calendar day.
const dayKey = (iso: string) => {
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const groups = computed(() => {
  const out: { day: string; label: string; age: string; items: ChangelogEntry[] }[] = []
  const dayFmt = new Intl.DateTimeFormat(locale.value, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
  const rtf = new Intl.RelativeTimeFormat(locale.value, { numeric: 'auto' })
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  for (const e of filtered.value) {
    const key = dayKey(e.date)
    let group = out[out.length - 1]
    if (!group || group.day !== key) {
      const d = new Date(e.date)
      d.setHours(0, 0, 0, 0)
      const days = Math.round((d.getTime() - today.getTime()) / 86_400_000)
      group = {
        day: key,
        label: dayFmt.format(new Date(e.date)),
        age: days >= -1 ? rtf.format(days, 'day') : formatAge(e.date, locale.value, 'long'),
        items: [],
      }
      out.push(group)
    }
    group.items.push(e)
  }
  return out
})

// Type badge colours: tinted, readable in both themes.
const TYPE_CLASS: Record<string, string> = {
  feat: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/30',
  fix: 'bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/30',
  perf: 'bg-violet-500/10 text-violet-700 dark:text-violet-300 border-violet-500/30',
  refactor: 'bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/30',
  docs: 'bg-blue-500/10 text-blue-700 dark:text-blue-300 border-blue-500/30',
}
const typeClass = (key: string) => TYPE_CLASS[key] ?? 'bg-muted text-muted-foreground border-border'
</script>

<template>
  <div class="mx-auto w-full max-w-3xl px-4 pb-16 pt-8 sm:px-6 sm:pt-12">
    <header class="mb-5">
      <h1 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ t('changelog.title') }}</h1>
      <p class="mt-1 text-sm text-muted-foreground">{{ t('changelog.subtitle') }}</p>
    </header>

    <div
      v-if="error"
      class="mb-4 rounded-md bg-destructive/10 p-3 text-sm text-destructive"
    >
      {{ t('changelog.loadError') }}
    </div>

    <!-- The running build -->
    <Card v-if="meta" class="mb-6 gap-0 py-0">
      <CardContent class="px-4 py-3 sm:px-5 sm:py-4">
        <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
          <dt class="text-muted-foreground">{{ t('changelog.version') }}</dt>
          <dd class="min-w-0 font-mono font-medium break-words">{{ version }}</dd>

          <dt class="text-muted-foreground">{{ t('changelog.commit') }}</dt>
          <dd class="flex min-w-0 items-start gap-1.5">
            <span class="min-w-0 font-mono text-xs leading-5 break-all select-all">
              {{ meta.git_sha_full || meta.git_sha || '—' }}
            </span>
            <button
              v-if="meta.git_sha_full || meta.git_sha"
              type="button"
              class="shrink-0 rounded p-0.5 text-muted-foreground transition-colors hover:text-foreground"
              :title="copied ? t('changelog.copied') : t('changelog.copyHash')"
              :aria-label="copied ? t('changelog.copied') : t('changelog.copyHash')"
              @click="copySha"
            >
              <Check v-if="copied" class="size-3.5" />
              <Copy v-else class="size-3.5" />
            </button>
          </dd>

          <template v-if="meta.commit_subject">
            <dt class="sr-only">{{ t('changelog.commitMessage') }}</dt>
            <dd class="col-start-2 -mt-1 min-w-0 text-xs text-muted-foreground break-words">
              {{ meta.commit_subject }}
            </dd>
          </template>

          <template v-if="meta.commit_date">
            <dt class="text-muted-foreground">{{ t('changelog.committed') }}</dt>
            <dd class="min-w-0">
              {{ fmtDateTime(meta.commit_date) }}
              <span class="text-muted-foreground">· {{ formatAge(meta.commit_date, locale) }}</span>
            </dd>
          </template>

          <template v-if="deployed">
            <dt class="text-muted-foreground">{{ deployedLabel }}</dt>
            <dd class="min-w-0">
              {{ fmtDateTime(deployed) }}
              <span class="text-muted-foreground">· {{ formatAge(deployed, locale) }}</span>
            </dd>
          </template>

          <dt class="text-muted-foreground">{{ t('changelog.environment') }}</dt>
          <dd class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span class="font-mono">{{ meta.env }}</span>
            <span v-if="meta.branch" class="min-w-0 truncate font-mono text-xs text-muted-foreground" :title="t('changelog.branch')">
              {{ meta.branch }}
            </span>
            <span v-if="meta.image_tag" class="min-w-0 truncate font-mono text-xs text-muted-foreground" :title="t('changelog.imageTag')">
              {{ meta.image_tag }}
            </span>
          </dd>
        </dl>
      </CardContent>
    </Card>

    <!-- Type filter -->
    <div v-if="typeCounts.length" class="mb-4 flex flex-wrap gap-1 sm:gap-1.5" role="group" :aria-label="t('changelog.filterLabel')">
      <Button
        size="sm"
        :variant="activeType === null ? 'default' : 'outline'"
        class="h-6 gap-1 px-2 text-[11px] sm:h-7 sm:px-2.5 sm:text-xs"
        :aria-pressed="activeType === null"
        @click="activeType = null"
      >
        {{ t('changelog.filterAll') }}
        <span class="tabular-nums opacity-70">{{ entries.length }}</span>
      </Button>
      <Button
        v-for="tc in typeCounts"
        :key="tc.key"
        size="sm"
        :variant="activeType === tc.key ? 'default' : 'outline'"
        class="h-6 gap-1 px-2 text-[11px] sm:h-7 sm:px-2.5 sm:text-xs"
        :aria-pressed="activeType === tc.key"
        @click="activeType = activeType === tc.key ? null : tc.key"
      >
        {{ t(`changelog.types.${tc.key}`) }}
        <span class="tabular-nums opacity-70">{{ tc.count }}</span>
      </Button>
    </div>

    <p v-if="loading" class="text-sm text-muted-foreground">{{ t('common.loading') }}</p>
    <p v-else-if="!entries.length && !error" class="text-sm text-muted-foreground">
      {{ t('changelog.empty') }}
    </p>

    <!-- Changelog, grouped by day -->
    <section v-for="g in groups" :key="g.day" class="mb-5">
      <h2 class="mb-1.5 flex items-baseline gap-2 border-b pb-1 text-xs font-medium text-muted-foreground">
        <span class="text-foreground">{{ g.label }}</span>
        <span>{{ g.age }}</span>
      </h2>
      <ul class="divide-y divide-border/50">
        <li v-for="e in g.items" :key="e.sha" class="flex min-w-0 items-start gap-2 py-1.5 text-sm">
          <Badge
            variant="outline"
            class="mt-0.5 w-14 shrink-0 px-1 py-0 font-mono text-[10px] uppercase"
            :class="typeClass(typeKey(e))"
          >
            {{ e.type || '—' }}
          </Badge>
          <div class="min-w-0 flex-1 leading-snug break-words">
            <span v-if="e.scope" class="mr-1 font-mono text-xs text-muted-foreground">{{ e.scope }}</span>
            <span v-if="e.breaking" class="mr-1 text-xs font-semibold text-destructive">{{ t('changelog.breaking') }}</span>
            <span>{{ e.description || e.subject }}</span>
          </div>
          <code class="mt-0.5 shrink-0 font-mono text-[11px] text-muted-foreground">{{ e.sha }}</code>
        </li>
      </ul>
    </section>
  </div>
</template>
