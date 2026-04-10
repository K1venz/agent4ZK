<script setup lang="ts">
import { computed } from 'vue'
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'
import type { ChatMessage } from '@/stores/chat'
import MessageActions from './MessageActions.vue'
import { User, Bot } from 'lucide-vue-next'

const props = defineProps<{
  messages: ChatMessage[]
  isStreaming: boolean
}>()

const emit = defineEmits<{
  regenerate: []
}>()

const md = new MarkdownIt({
  highlight: (str, lang) => {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return hljs.highlight(str, { language: lang }).value
      } catch (e) {
        console.error(e)
      }
    }
    return ''
  },
  breaks: true,
  linkify: true
})

const messageGroups = computed(() => {
  const groups: Array<{ role: 'user' | 'assistant', messages: ChatMessage[] }> = []

  props.messages.forEach((msg) => {
    if (msg.role === 'system') return

    const lastGroup = groups[groups.length - 1]

    if (lastGroup && lastGroup.role === msg.role) {
      lastGroup.messages.push(msg)
    } else {
      groups.push({ role: msg.role as 'user' | 'assistant', messages: [msg] })
    }
  })

  return groups
})

function renderMarkdown(content: string) {
  if (!content) return ''
  return md.render(content)
}
</script>

<template>
  <div class="max-w-3xl mx-auto py-6 px-4 space-y-6">
    <div
      v-for="(group, groupIndex) in messageGroups"
      :key="`group-${groupIndex}`"
      class="flex gap-4"
      :class="group.role === 'user' ? 'justify-end' : 'justify-start'"
    >
      <div
        v-if="group.role === 'assistant'"
        class="w-8 h-8 rounded-full bg-accent flex items-center justify-center flex-shrink-0"
      >
        <Bot :size="16" class="text-white" />
      </div>

      <div class="flex flex-col gap-1 max-w-[85%]">
        <div
          v-for="message in group.messages"
          :key="message.id"
          class="rounded-2xl px-4 py-3 relative"
          :class="[
            group.role === 'user'
              ? 'bg-accent text-white rounded-br-sm'
              : 'bg-transparent text-gray-900 dark:text-dark-text rounded-bl-sm',
            message.status === 'streaming' ? 'animate-pulse-slow' : ''
          ]"
        >
          <div
            v-if="message.content"
            class="markdown-content prose prose-sm dark:prose-invert max-w-none"
            :class="group.role === 'user' ? 'prose-invert prose-p:text-white prose-headings:text-white prose-strong:text-white' : ''"
            v-html="renderMarkdown(message.content)"
          />

          <div
            v-else-if="message.status === 'streaming'"
            class="flex items-center gap-1 text-sm opacity-70"
          >
            <span class="typing-dot"></span>
            <span class="typing-dot"></span>
            <span class="typing-dot"></span>
          </div>

          <div
            v-else-if="message.status === 'pending'"
            class="text-sm text-yellow-500"
          >
            Waiting for approval...
          </div>

          <div
            v-if="message.status && message.status !== 'completed'"
            class="flex items-center gap-2 mt-2 text-xs"
            :class="message.status === 'streaming' ? 'opacity-70' : 'text-yellow-500'"
          >
            <div v-if="message.status === 'streaming'" class="flex items-center gap-1">
              <span class="typing-dot"></span>
              <span class="typing-dot"></span>
              <span class="typing-dot"></span>
            </div>
            <span v-else-if="message.status === 'pending'">Waiting for approval...</span>
            <span v-else-if="message.status === 'failed'">Failed</span>
          </div>

          <MessageActions
            v-if="group.role === 'assistant' && message.status === 'completed'"
            class="mt-2"
            :message="message"
            @regenerate="emit('regenerate')"
          />

          <div
            v-if="group.role === 'assistant' && message.tokenUsage"
            class="mt-2 text-[11px] text-gray-400 dark:text-neutral-500 font-mono"
          >
            {{ `In ${message.tokenUsage.input_tokens} · Out ${message.tokenUsage.output_tokens} · Cache ${message.tokenUsage.cached_tokens}` }}
          </div>
        </div>

        <span class="text-xs text-gray-400 dark:text-dark-muted/60 px-1">
          {{ new Date(group.messages[0].timestamp).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }) }}
        </span>
      </div>

      <div
        v-if="group.role === 'user'"
        class="w-8 h-8 rounded-full bg-neutral-800 dark:bg-neutral-700 flex items-center justify-center flex-shrink-0"
      >
        <User :size="16" class="text-neutral-300" />
      </div>
    </div>
  </div>
</template>
