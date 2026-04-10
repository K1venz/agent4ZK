<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { ArrowUp, Paperclip, Plus } from 'lucide-vue-next'

const props = defineProps<{
  disabled?: boolean
}>()

const emit = defineEmits<{
  send: [content: string, files?: File[]]
  stop: []
}>()

const textareaRef = ref<HTMLTextAreaElement | null>(null)
const fileInputRef = ref<HTMLInputElement | null>(null)
const message = ref('')
const selectedFiles = ref<File[]>([])

const canSend = computed(() => message.value.trim().length > 0 && !props.disabled)

function adjustHeight(reset = false) {
  const textarea = textareaRef.value
  if (!textarea) return

  if (reset) {
    textarea.style.height = '52px'
    return
  }

  textarea.style.height = '52px'
  const newHeight = Math.max(52, Math.min(textarea.scrollHeight, 180))
  textarea.style.height = `${newHeight}px`
}

function handleInput() {
  adjustHeight()
}

function handleKeyDown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    sendMessage()
  }
}

function sendMessage() {
  const trimmed = message.value.trim()
  if (!trimmed || props.disabled) return

  emit('send', trimmed, selectedFiles.value.length > 0 ? selectedFiles.value : undefined)

  message.value = ''
  selectedFiles.value = []
  adjustHeight(true)
}

function handleFileSelect(e: Event) {
  const target = e.target as HTMLInputElement
  const files = Array.from(target.files || [])
  selectedFiles.value.push(...files)
  target.value = ''
}

function removeFile(index: number) {
  selectedFiles.value.splice(index, 1)
}

function handleResize() {
  adjustHeight()
}

onMounted(() => {
  window.addEventListener('resize', handleResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
})

defineExpose({
  focus: () => textareaRef.value?.focus()
})
</script>

<template>
  <div class="flex flex-col items-center w-full max-w-4xl mx-auto p-4 space-y-3">
    <div class="w-full">
      <div class="relative bg-neutral-900 dark:bg-neutral-900 rounded-[28px] border border-neutral-800 dark:border-neutral-800 shadow-[0_8px_30px_rgba(0,0,0,0.18)]">
        <div class="overflow-y-auto">
          <textarea
            ref="textareaRef"
            v-model="message"
            :disabled="disabled"
            rows="1"
            placeholder="Ask Dodo a question..."
            class="w-full px-5 py-3.5 resize-none bg-transparent border-none text-white text-[15px] leading-6 focus:outline-none focus-visible:ring-0 focus-visible:ring-offset-0 placeholder:text-neutral-500 placeholder:text-[15px] min-h-[52px]"
            :style="{ overflow: 'hidden' }"
            @input="handleInput"
            @keydown="handleKeyDown"
          />
        </div>

        <div class="flex items-center justify-between px-3 pb-3">
          <div class="flex items-center gap-2">
            <input
              ref="fileInputRef"
              type="file"
              multiple
              class="hidden"
              @change="handleFileSelect"
            >
            <button
              type="button"
              class="group p-2 hover:bg-neutral-800 dark:hover:bg-neutral-800 rounded-lg transition-colors flex items-center gap-1"
              @click="fileInputRef?.click()"
            >
              <Paperclip class="w-4 h-4 text-white" />
              <span class="text-xs text-zinc-400 hidden group-hover:inline transition-opacity">
                Attach
              </span>
            </button>
          </div>

          <div class="flex items-center gap-2">
            <button
              type="button"
              class="px-2.5 py-1.5 rounded-full text-xs text-zinc-400 transition-colors border border-dashed border-zinc-700 hover:border-zinc-600 hover:bg-zinc-800 flex items-center justify-between gap-1.5"
            >
              <Plus class="w-4 h-4" />
              Project
            </button>
            <button
              type="button"
              class="px-2 py-2 rounded-full text-sm transition-colors border border-zinc-700 hover:border-zinc-600 hover:bg-zinc-800 flex items-center justify-between gap-1"
              :class="canSend ? 'bg-white text-black border-white' : 'text-zinc-400'"
              :disabled="!canSend"
              @click="sendMessage"
            >
              <ArrowUp
                class="w-4 h-4"
                :class="canSend ? 'text-black' : 'text-zinc-400'"
              />
              <span class="sr-only">Send</span>
            </button>
          </div>
        </div>
      </div>

      <div
        v-if="selectedFiles.length > 0"
        class="flex flex-wrap gap-2 mt-3"
      >
        <div
          v-for="(file, index) in selectedFiles"
          :key="index"
          class="flex items-center gap-2 px-3 py-1.5 bg-neutral-800 text-zinc-300 rounded-full text-sm"
        >
          <span class="truncate max-w-[150px]">{{ file.name }}</span>
          <button
            class="text-zinc-500 hover:text-zinc-300"
            @click="removeFile(index)"
          >
            <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <line x1="18" y1="6" x2="6" y2="18"></line>
              <line x1="6" y1="6" x2="18" y2="18"></line>
            </svg>
          </button>
        </div>
      </div>
    </div>

    <div v-if="!disabled" class="flex items-center justify-center gap-3 mt-4">
      <button
        type="button"
        class="flex items-center gap-2 px-3 py-2 bg-neutral-900 border border-neutral-800 rounded-full text-sm text-zinc-300 hover:bg-neutral-800 transition-colors"
        @click="fileInputRef?.click()"
      >
        <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M15.75 6a3.75 3.75 0 1 1 1-7.5 0 3.75 3.75 0 0 1 1 1 7.5ZM12 10.5a3.75 3.75 0 1 0 0-7.5 3.75 3.75 0 1 0 0 0 7.5Z" />
          <path stroke-linecap="round" stroke-linejoin="round" d="M5.636 5.636a9 9 0 1 0 1 1 1-12.72 0" />
          <path stroke-linecap="round" stroke-linejoin="round" d="M12 2.25V4.5" />
          <path stroke-linecap="round" stroke-linejoin="round" d="M7.5 12a4.5 4.5 0 0 0 0 0 9 4.5 4.5 0 0 0 0 0-9Z" />
        </svg>
        <span>Upload image</span>
      </button>
      <button
        type="button"
        class="flex items-center gap-2 px-3 py-2 bg-neutral-900 border border-neutral-800 rounded-full text-sm text-zinc-300 hover:bg-neutral-800 transition-colors"
      >
        <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M2.25 12.75V12A2.25 2.25 0 0 1 4.5 9.75h15A2.25 2.25 0 0 1 21.75 12v.75m-8.69-6.64a2.25 2.25 0 0 0-3.07-3.075l-8.25 3.75m0 0a3 3 0 0 0 1-2.912 0l-8.25-3.75a3 3 0 0 0 1-2.912 0" />
        </svg>
        <span>New project</span>
      </button>
    </div>
  </div>
</template>
