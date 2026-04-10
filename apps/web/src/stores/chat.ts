import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { type EventRecord, type TokenUsage, createEventStream } from '@/services/api'

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  timestamp: string
  runId?: string
  status?: 'pending' | 'streaming' | 'completed' | 'failed'
  tokenUsage?: TokenUsage
}

const EMPTY_USAGE: TokenUsage = {
  input_tokens: 0,
  output_tokens: 0,
  cached_tokens: 0
}

export const useChatStore = defineStore('chat', () => {
  const messages = ref<ChatMessage[]>([])
  const isStreaming = ref(false)
  const currentRunId = ref<string | null>(null)
  const currentAssistantMessageId = ref<string | null>(null)
  const eventStreamCloser = ref<(() => void) | null>(null)
  const currentPhase = ref('Idle')
  const currentTokenUsage = ref<TokenUsage>({ ...EMPTY_USAGE })

  const lastAssistantMessage = computed(() =>
    [...messages.value].reverse().find((m) => m.role === 'assistant')
  )

  function addUserMessage(content: string) {
    const message: ChatMessage = {
      id: `msg-${Date.now()}`,
      role: 'user',
      content,
      timestamp: new Date().toISOString()
    }
    messages.value.push(message)
  }

  function addAssistantMessage(runId: string) {
    if (messages.value.find((message) => message.id === runId && message.role === 'assistant')) {
      return
    }
    const message: ChatMessage = {
      id: runId,
      role: 'assistant',
      content: '',
      timestamp: new Date().toISOString(),
      runId,
      status: 'streaming',
      tokenUsage: { ...EMPTY_USAGE }
    }
    messages.value.push(message)
    currentRunId.value = runId
    currentAssistantMessageId.value = runId
    isStreaming.value = true
    currentPhase.value = 'Thinking'
    currentTokenUsage.value = { ...EMPTY_USAGE }
  }

  function updateMessageContent(messageId: string, content: string) {
    const message = messages.value.find((m) => m.id === messageId)
    if (message) {
      message.content = content
    }
  }

  function appendToMessage(messageId: string, content: string) {
    const message = messages.value.find((m) => m.id === messageId)
    if (message) {
      message.content += content
    }
  }

  function setMessageStatus(messageId: string, status: ChatMessage['status']) {
    const message = messages.value.find((m) => m.id === messageId)
    if (message) {
      message.status = status
    }
  }

  function setMessageTokenUsage(messageId: string, usage: TokenUsage) {
    const message = messages.value.find((m) => m.id === messageId)
    if (message) {
      message.tokenUsage = { ...usage }
    }
  }

  function clearMessages() {
    messages.value = []
    stopStreaming()
    currentPhase.value = 'Idle'
    currentTokenUsage.value = { ...EMPTY_USAGE }
  }

  function setStreaming(runId: string | null) {
    currentRunId.value = runId
    currentAssistantMessageId.value = runId
    isStreaming.value = runId !== null
    if (runId === null) {
      currentPhase.value = 'Idle'
    }
  }

  function startStreaming(runId: string) {
    stopStreaming()
    setStreaming(runId)
    addAssistantMessage(runId)
    const stream = createEventStream(
      runId,
      (event) => handleEvent(event),
      async () => {
        try {
          const assistantId = currentAssistantMessageId.value
          if (assistantId) {
            setMessageStatus(assistantId, 'completed')
          }
          currentPhase.value = 'Completed'
        } finally {
          stopStreaming()
        }
      },
      () => {
        const assistantId = currentAssistantMessageId.value
        if (assistantId) {
          appendToMessage(assistantId, '\n\nFailed to receive live updates.')
          setMessageStatus(assistantId, 'failed')
        }
        currentPhase.value = 'Connection lost'
        stopStreaming()
      }
    )
    eventStreamCloser.value = stream.close
  }

  function stopStreaming() {
    eventStreamCloser.value?.()
    eventStreamCloser.value = null
    isStreaming.value = false
    currentRunId.value = null
    currentAssistantMessageId.value = null
  }

  function handleEvent(event: EventRecord) {
    const payload = event.payload
    const runId = currentRunId.value
    const assistantMessageId = currentAssistantMessageId.value

    if (!runId || !assistantMessageId) {
      return
    }

    switch (event.event_type) {
      case 'loop_started':
        currentPhase.value = 'Thinking'
        break

      case 'model_stream_delta':
        if (typeof payload?.delta === 'string' && payload.delta.length > 0) {
          appendToMessage(assistantMessageId, String(payload.delta))
          setMessageStatus(assistantMessageId, 'streaming')
          currentPhase.value = 'Streaming response'
        }
        if (payload?.token_usage && typeof payload.token_usage === 'object') {
          const usage = payload.token_usage as TokenUsage
          currentTokenUsage.value = { ...usage }
          setMessageTokenUsage(assistantMessageId, usage)
        }
        break

      case 'token_usage_updated':
        if (payload?.cumulative && typeof payload.cumulative === 'object') {
          const usage = payload.cumulative as TokenUsage
          currentTokenUsage.value = { ...usage }
          setMessageTokenUsage(assistantMessageId, usage)
        }
        break

      case 'tool_batch_started':
        currentPhase.value = 'Running tools'
        break

      case 'tool_completed':
      case 'tool_batch_applied':
        currentPhase.value = 'Applying tool results'
        break

      case 'memory_committed':
        currentPhase.value = 'Saving memory'
        break

      case 'compaction_applied':
        currentPhase.value = 'Compacting context'
        break

      case 'model_completed':
        if (
          payload?.action_type === 'final_answer' &&
          typeof payload?.message === 'string' &&
          payload.message.trim() &&
          !messages.value.find((message) => message.id === assistantMessageId)?.content
        ) {
          updateMessageContent(assistantMessageId, String(payload.message))
        }
        if (payload?.action_type === 'tool_use') {
          currentPhase.value = 'Planning tool calls'
        }
        break

      case 'approval_recorded':
        if (payload?.status === 'pending') {
          if (!messages.value.find((message) => message.id === assistantMessageId)?.content) {
            updateMessageContent(
              assistantMessageId,
              'This action is waiting for your approval before continuing.'
            )
          }
          setMessageStatus(assistantMessageId, 'pending')
          currentPhase.value = 'Waiting for approval'
        }
        break

      case 'run_completed': {
        const currentContent = messages.value.find((message) => message.id === assistantMessageId)?.content || ''
        if (typeof payload?.output === 'string' && payload.output.trim() && !currentContent.trim()) {
          updateMessageContent(assistantMessageId, String(payload.output))
        } else if (!currentContent.trim()) {
          updateMessageContent(assistantMessageId, 'No textual response returned.')
        }
        setMessageStatus(assistantMessageId, 'completed')
        currentPhase.value = 'Completed'
        stopStreaming()
        break
      }

      case 'run_failed':
        if (typeof payload?.error === 'string' && payload.error.trim()) {
          updateMessageContent(assistantMessageId, String(payload.error))
        } else if (!messages.value.find((message) => message.id === assistantMessageId)?.content) {
          updateMessageContent(assistantMessageId, 'Run failed without a textual error message.')
        }
        setMessageStatus(assistantMessageId, 'failed')
        currentPhase.value = 'Failed'
        stopStreaming()
        break
    }
  }

  return {
    messages,
    isStreaming,
    currentRunId,
    currentPhase,
    currentTokenUsage,
    lastAssistantMessage,
    addUserMessage,
    addAssistantMessage,
    updateMessageContent,
    appendToMessage,
    setMessageStatus,
    setMessageTokenUsage,
    clearMessages,
    setStreaming,
    startStreaming,
    stopStreaming
  }
})
