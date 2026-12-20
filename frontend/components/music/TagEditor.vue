<script setup lang="ts">
// Owner-only tag editor for one song. Tags are typed as facet:value; the
// words already in the owner's vocabulary are offered as suggestions so the
// same style is not spelled three ways.
import { Loader2, Plus } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import { normalizeTag } from '@/utils/musicTags'
import { useMusicLibrary } from '@/composables/useMusicLibrary'

const props = defineProps<{ requestId: string | number; tags: string[] }>()
const emit = defineEmits<{ saved: [tags: string[]]; cancel: [] }>()
const { t } = useI18n()
const { setTags, facets } = useMusicLibrary()

const draft = ref<string[]>([...props.tags])
const input = ref('')
const error = ref('')
const saving = ref(false)
const suggestions = ref<string[]>([])
const listId = `music-tag-suggestions-${useId()}`

onMounted(async () => {
  try {
    const f = await facets({ scope: 'mine' })
    suggestions.value = Object.values(f.facets).flat().map((v) => v.tag)
  } catch {
    /* suggestions are a nicety */
  }
})

const add = () => {
  const parts = input.value.split(',').map((s) => s.trim()).filter(Boolean)
  for (const raw of parts) {
    const tag = normalizeTag(raw)
    if (!tag) {
      error.value = t('music.track.invalidTag')
      return
    }
    if (!draft.value.includes(tag)) draft.value.push(tag)
  }
  input.value = ''
  error.value = ''
}

const remove = (tag: string) => {
  draft.value = draft.value.filter((x) => x !== tag)
}

const save = async () => {
  if (input.value.trim()) add()
  if (error.value) return
  saving.value = true
  try {
    const stored = await setTags(props.requestId, draft.value)
    toast.success(t('music.track.tagsSaved'))
    emit('saved', stored)
  } catch (e) {
    toast.error((e as Error)?.message || t('music.track.tagsFailed'))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="space-y-3 rounded-lg border bg-muted/30 p-3" data-testid="music-tag-editor">
    <div v-if="draft.length" class="flex flex-wrap gap-1.5">
      <MusicTagChip
        v-for="tag in draft"
        :key="tag"
        :tag="tag"
        :to="false"
        show-facet
        removable
        size="sm"
        @remove="remove"
      />
    </div>
    <p v-else class="text-sm text-muted-foreground">{{ t('music.track.noTags') }}</p>
    <form class="flex gap-2" @submit.prevent="add">
      <Input
        v-model="input"
        :list="listId"
        :placeholder="t('music.track.tagPlaceholder')"
        class="h-9 min-w-0 flex-1 font-mono text-sm"
        autocapitalize="off"
        autocomplete="off"
        :aria-label="t('music.track.addTag')"
        @keydown="(e: KeyboardEvent) => { if (e.key === ',') { e.preventDefault(); add() } }"
      />
      <datalist :id="listId">
        <option v-for="s in suggestions" :key="s" :value="s" />
      </datalist>
      <Button type="submit" variant="outline" size="icon" class="size-9 shrink-0" :aria-label="t('music.track.addTag')">
        <Plus class="size-4" />
      </Button>
    </form>
    <p class="text-xs" :class="error ? 'text-destructive' : 'text-muted-foreground'">
      {{ error || t('music.track.tagsHint') }}
    </p>
    <div class="flex justify-end gap-2">
      <Button variant="ghost" size="sm" @click="emit('cancel')">{{ t('common.cancel') }}</Button>
      <Button size="sm" class="gap-1.5" :disabled="saving" @click="save">
        <Loader2 v-if="saving" class="size-4 animate-spin" />
        {{ t('common.save') }}
      </Button>
    </div>
  </div>
</template>
