<script setup lang="ts">
import { ref } from 'vue'
import type { ChatMessage } from '@/stores/chat'
import { MoreHorizontal, RotateCcw } from 'lucide-vue-next'

defineProps<{
  message: ChatMessage
}>()

const emit = defineEmits<{
  regenerate: []
}>()

const showMenu = ref(false)

function handleRegenerate() {
  emit('regenerate')
  showMenu.value = false
}
</script>

<template>
  <div class="relative">
    <button
      class="flex items-center gap-1 px-2 py-1 text-xs text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200 hover:bg-neutral-800/50 rounded transition-colors"
      @click="showMenu = !showMenu"
    >
      <MoreHorizontal :size="14" />
    </button>

    <Transition name="dropdown">
      <div
        v-if="showMenu"
        class="absolute bottom-full left-0 mb-2 bg-neutral-800 border border-neutral-700 rounded-lg shadow-lg py-1 z-10 w-28"
        @click.stop
      >
        <button
          class="w-full flex items-center gap-2 px-3 py-1.5 text-sm text-gray-300 hover:bg-neutral-700 transition-colors"
          @click="handleRegenerate"
        >
          <RotateCcw :size="14" />
          Regenerate
        </button>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.dropdown-enter-active,
.dropdown-leave-active {
  transition: all 0.15s ease;
}

.dropdown-enter-from,
.dropdown-leave-to {
  opacity: 0;
  transform: translateY(5px);
}
</style>
