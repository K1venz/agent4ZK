<script setup lang="ts">
import type { Session } from '@/services/api'
import { MoreHorizontal } from 'lucide-vue-next'

defineProps<{
  sidebarOpen: boolean
  session: Session | null
  phase?: string
  tokenText?: string
}>()

const emit = defineEmits<{
  toggleSidebar: []
  newChat: []
}>()
</script>

<template>
  <div class="h-14 flex items-center justify-between px-2">
    <button
      class="p-2.5 -ml-2.5 text-gray-700 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-neutral-800 rounded-lg transition-colors"
      @click="emit('toggleSidebar')"
    >
      <MoreHorizontal :size="20" />
    </button>

    <div class="flex items-center gap-2">
      <div
        v-if="phase || tokenText"
        class="hidden md:flex items-center gap-2 px-2.5 py-1 rounded-full bg-gray-100 dark:bg-neutral-900 border border-gray-200 dark:border-neutral-800"
      >
        <span v-if="phase" class="text-xs text-gray-600 dark:text-gray-300">
          {{ phase }}
        </span>
        <span
          v-if="tokenText"
          class="text-xs text-gray-500 dark:text-gray-400 font-mono"
        >
          {{ tokenText }}
        </span>
      </div>
      <span class="text-sm font-medium text-gray-700 dark:text-gray-300 truncate max-w-[200px]">
        {{ session?.metadata?.title || 'Agent4ZK' }}
      </span>
      <button
        class="px-3 py-1.5 text-sm text-gray-700 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-neutral-800 rounded-lg transition-colors"
        @click="emit('newChat')"
      >
        New chat
      </button>
    </div>
  </div>
</template>
