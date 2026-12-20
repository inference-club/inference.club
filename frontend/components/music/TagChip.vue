<script setup lang="ts">
// One music tag as a chip: a facet-coloured dot and the human label. Links to
// the tag's page unless `to` is false; `removable` adds a remove button (filter
// bars, the tag editor).
import { X } from 'lucide-vue-next'
import { facetDot, splitTag, tagLabel, tagPath } from '@/utils/musicTags'

const props = withDefaults(
  defineProps<{
    tag: string
    count?: number | null
    /** Link target; false renders a plain chip. Defaults to the tag page. */
    to?: string | false
    removable?: boolean
    /** Prefix the facet name ("Instrument · congas"). */
    showFacet?: boolean
    size?: 'sm' | 'md'
    active?: boolean
  }>(),
  { count: null, to: undefined, removable: false, showFacet: false, size: 'md', active: false },
)
const emit = defineEmits<{ remove: [tag: string] }>()
const { t, te } = useI18n()

const parts = computed(() => splitTag(props.tag))
const label = computed(() => tagLabel(props.tag))
const facetName = computed(() =>
  te(`music.facets.${parts.value.facet}`) ? t(`music.facets.${parts.value.facet}`) : parts.value.facet,
)
const LinkTag = resolveComponent('NuxtLink')
const href = computed(() => (props.to === false ? null : props.to ?? tagPath(props.tag)))
const cls = computed(() => [
  'inline-flex max-w-full min-w-0 items-center gap-1.5 rounded-full border transition-colors',
  props.size === 'sm' ? 'h-6 px-2 text-xs' : 'h-8 px-3 text-sm',
  props.active
    ? 'border-primary/50 bg-primary/10 text-foreground'
    : 'bg-background text-foreground/90',
  href.value ? 'hover:border-primary/50 hover:bg-accent' : '',
])
</script>

<template>
  <component
    :is="href ? LinkTag : 'span'"
    :to="href || undefined"
    :class="cls"
    :title="tag"
    @click.stop
  >
    <span class="size-1.5 shrink-0 rounded-full" :class="facetDot(parts.facet)" aria-hidden="true" />
    <span v-if="showFacet" class="shrink-0 text-muted-foreground">{{ facetName }} ·</span>
    <span class="min-w-0 truncate">{{ label }}</span>
    <span v-if="count != null" class="shrink-0 tabular-nums text-muted-foreground">{{ count }}</span>
    <button
      v-if="removable"
      type="button"
      class="-mr-1 shrink-0 rounded-full p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
      :aria-label="t('music.removeTag', { tag: label })"
      @click.stop.prevent="emit('remove', tag)"
    >
      <X class="size-3" />
    </button>
  </component>
</template>
