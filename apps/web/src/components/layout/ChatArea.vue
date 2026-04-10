<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useChatStore } from '@/stores/chat'
import { useSessionStore } from '@/stores/session'
import { apiService } from '@/services/api'
import ChatMessages from '@/components/chat/ChatMessages.vue'
import ChatInput from '@/components/chat/ChatInput.vue'
import ChatHeader from '@/components/chat/ChatHeader.vue'
import ApprovalModal from '@/components/chat/ApprovalModal.vue'

defineProps<{
  sidebarOpen: boolean
}>()

const emit = defineEmits<{
  toggleSidebar: []
}>()

const chatStore = useChatStore()
const sessionStore = useSessionStore()

const messagesContainer = ref<HTMLElement | null>(null)
const approvalModalOpen = ref(false)
const currentApprovalRunId = ref<string | null>(null)

const hasMessages = computed(() => chatStore.messages.length > 0)
const tokenText = computed(() => {
  const usage = chatStore.currentTokenUsage
  const total = usage.input_tokens + usage.output_tokens
  if (!total && !chatStore.isStreaming) {
    return ''
  }
  return `In ${usage.input_tokens} · Out ${usage.output_tokens} · Cache ${usage.cached_tokens}`
})

watch(
  () => chatStore.messages.length,
  async () => {
    await nextTick()
    scrollToBottom()
  }
)

function scrollToBottom() {
  if (messagesContainer.value) {
    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight
  }
}

async function handleSendMessage(content: string, attachments?: File[]) {
  if (!sessionStore.currentSessionId) {
    const session = await sessionStore.createSession({
      title: content.substring(0, 50) + (content.length > 50 ? '...' : '')
    })
    sessionStore.setCurrentSession(session.session_id)
  }

  chatStore.addUserMessage(content)

  let attachmentIds: string[] = []
  if (attachments && attachments.length > 0) {
    try {
      const files = await apiService.uploadFiles(attachments, sessionStore.currentSessionId!)
      attachmentIds = files.map((f) => f.file_id)
    } catch (error) {
      console.error('Failed to upload files:', error)
    }
  }

  try {
    const result = await apiService.createRun({
      session_id: sessionStore.currentSessionId!,
      input_text: content,
      mode: 'auto',
      attachment_ids: attachmentIds
    })
    sessionStore.addRun(result.run)
    chatStore.startStreaming(result.run.run_id)
  } catch (error) {
    console.error('Failed to create run:', error)
  }
}

function handleApprove(runId: string, approved: boolean) {
  apiService.approveRun(runId, approved).catch(console.error)
  approvalModalOpen.value = false
  currentApprovalRunId.value = null
}

function handleRegenerate() {
  const messages = chatStore.messages
  const lastUserMessage = [...messages].reverse().find((m) => m.role === 'user')
  if (lastUserMessage) {
    const lastAssistantIndex = messages.length - 1 - [...messages].reverse().findIndex((m) => m.role === 'assistant')
    if (lastAssistantIndex >= 0) {
      chatStore.messages.splice(lastAssistantIndex, 1)
    }
    handleSendMessage(lastUserMessage.content)
  }
}

function handleNewChat() {
  chatStore.clearMessages()
  sessionStore.setCurrentSession(null)
}

watch(
  () => sessionStore.currentSessionId,
  (sessionId) => {
    if (sessionId && chatStore.messages.length === 0) {}
  }
)
</script>

<template>
  <div class="flex flex-col h-full bg-white dark:bg-black">
    <ChatHeader
      :sidebar-open="sidebarOpen"
      :session="sessionStore.currentSession"
      :phase="chatStore.currentPhase"
      :token-text="tokenText"
      @toggle-sidebar="emit('toggleSidebar')"
      @new-chat="handleNewChat"
    />

    <div
      ref="messagesContainer"
      class="flex-1 overflow-y-auto custom-scrollbar"
      :class="{ 'flex items-center justify-center': !hasMessages }"
    >
      <ChatMessages
        v-if="hasMessages"
        :messages="chatStore.messages"
        :is-streaming="chatStore.isStreaming"
        @regenerate="handleRegenerate"
      />
      <div v-else class="flex flex-1 flex-col items-center justify-center h-full px-4">
        <h2 class="text-2xl font-semibold text-gray-900 dark:text-white mb-2">
          Agent4ZK
        </h2>
        <p class="text-gray-500 dark:text-gray-400 text-sm">
          How can I help you today?
        </p>
      </div>
    </div>

    <div class="p-4">
      <ChatInput
        :disabled="chatStore.isStreaming"
        @send="handleSendMessage"
        @stop="chatStore.stopStreaming"
      />
    </div>

    <ApprovalModal
      v-if="approvalModalOpen"
      :run-id="currentApprovalRunId"
      @approve="handleApprove"
      @close="approvalModalOpen = false"
    />
  </div>
</template>
