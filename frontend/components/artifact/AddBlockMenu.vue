<script setup lang="ts">
// "+" between blocks: pick what to add.
import { Code2, Film, Image as ImageIcon, Music, Plus, Type } from 'lucide-vue-next'
import type { BlockType } from '@/utils/artifactPrompts'

defineProps<{ label?: boolean }>()
const emit = defineEmits<{ (e: 'add', type: BlockType): void }>()
const { t } = useI18n()

const ITEMS: { type: BlockType; icon: typeof Type }[] = [
  { type: 'text', icon: Type },
  { type: 'html', icon: Code2 },
  { type: 'image', icon: ImageIcon },
  { type: 'video', icon: Film },
  { type: 'audio', icon: Music },
]
</script>

<template>
  <DropdownMenu>
    <DropdownMenuTrigger as-child>
      <Button
        variant="outline"
        size="sm"
        class="gap-1.5 rounded-full"
        :aria-label="t('artifacts.addBlock')"
        data-testid="artifact-add-block"
      >
        <Plus class="size-4" />
        <span v-if="label">{{ t('artifacts.addBlock') }}</span>
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="center" class="w-56">
      <DropdownMenuItem
        v-for="it in ITEMS"
        :key="it.type"
        class="gap-2"
        :data-testid="`artifact-add-${it.type}`"
        @select="emit('add', it.type)"
      >
        <component :is="it.icon" class="size-4" />
        <div class="min-w-0">
          <div class="text-sm">{{ t(`artifacts.blocks.${it.type}.name`) }}</div>
          <div class="truncate text-xs text-muted-foreground">{{ t(`artifacts.blocks.${it.type}.hint`) }}</div>
        </div>
      </DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
