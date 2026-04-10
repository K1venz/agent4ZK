<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useSessionStore } from '@/stores/session'
import {
  MessageSquare,
  Plus,
  Settings,
  Trash2,
  MoreHorizontal,
  ChevronLeft
} from 'lucide-vue-next'

const emit = defineEmits<{
  close: []
}>()

const router = useRouter()
const sessionStore = useSessionStore()

const menuOpen = ref<string | null>(null)

const groupedSessions = computed(() => {
  const groups: Record<string, typeof sessionStore.sessions> = {}
  const today = new Date()
  today.setHours(0, 0, 0, 0)

  sessionStore.sessions.forEach((session) => {
    const date = new Date(session.created_at)
    const diffDays = Math.floor((today.getTime() - date.getTime()) / (1000 * 60 * 60 * 24))

    let key = 'Older'
    if (diffDays === 0) key = 'Today'
    else if (diffDays === 1) key = 'Yesterday'
    else if (diffDays < 7) key = 'Previous 7 days'
    else if (diffDays < 30) key = 'Previous 30 days'

    if (!groups[key]) groups[key] = []
    groups[key].push(session)
  })

  return groups
})

async function handleNewChat() {
  try {
    await sessionStore.createSession({
      title: `Chat ${new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' })}`
    })
  } catch (error) {
    console.error('Failed to create session:', error)
  }
}

function selectSession(sessionId: string) {
  sessionStore.setCurrentSession(sessionId)
  if (window.innerWidth < 768) {
    emit('close')
  }
}

async function deleteSession(sessionId: string, event: Event) {
  event.stopPropagation()
  try {
    await sessionStore.deleteSession(sessionId)
  } catch (error) {
    console.error('Failed to delete session:', error)
  }
}

function toggleMenu(sessionId: string) {
  menuOpen.value = menuOpen.value === sessionId ? null : sessionId
}

function openSettings() {
  router.push('/settings')
  emit('close')
}

onMounted(() => {
  sessionStore.loadSessions()
})
</script>

<template>
  <div class="flex flex-col h-full bg-neutral-900 border-r border-neutral-800">
    <div class="flex items-center justify-between p-2">
      <button
        class="flex items-center gap-2 px-3 py-2.5 rounded-lg bg-neutral-800 hover:bg-neutral-700 transition-colors text-sm flex-1"
        @click="handleNewChat"
      >
        <Plus :size="16" />
        <span>New chat</span>
      </button>
      <button
        class="p-2 -mr-2 text-gray-400 hover:text-gray-200 md:hidden"
        @click="emit('close')"
      >
        <ChevronLeft :size="18" />
      </button>
    </div>

    <div class="flex-1 overflow-y-auto custom-scrollbar px-2">
      <div v-if="sessionStore.loading" class="flex items-center justify-center py-8 text-gray-400">
        Loading...
      </div>

      <div v-else class="space-y-4 py-2">
        <div v-for="(sessions, group) in groupedSessions" :key="group" class="space-y-0.5">
          <div class="px-2 py-1 text-xs font-medium text-gray-400">
            {{ group }}
          </div>
          <div
            v-for="session in sessions"
            :key="session.session_id"
            class="group relative"
          >
            <button
              class="w-full text-left px-2 py-2 rounded-lg transition-colors text-sm truncate flex items-center gap-2"
              :class="sessionStore.currentSessionId === session.session_id
                ? 'bg-neutral-800 text-white'
                : 'hover:bg-neutral-800/60 text-gray-300'"
              @click="selectSession(session.session_id)"
            >
              <MessageSquare :size="14" class="shrink-0" />
              <span class="truncate flex-1">
                {{ session.metadata.title || 'Untitled' }}
              </span>
            </button>

            <div class="absolute right-2 top-1.5 opacity-0 group-hover:opacity-100 transition-opacity">
              <button
                class="p-1 rounded hover:bg-neutral-700"
                @click="toggleMenu(session.session_id)"
              >
                <MoreHorizontal :size="14" />
              </button>
            </div>

            <div
              v-if="menuOpen === session.session_id"
              class="absolute right-2 top-8 bg-neutral-800 border border-neutral-700 rounded-lg shadow-lg py-1 z-10 w-28"
              @click.stop
            >
              <button
                class="w-full text-left px-3 py-1.5 text-sm text-red-400 hover:bg-neutral-700 flex items-center gap-2"
                @click="deleteSession(session.session_id, $event)"
              >
                <Trash2 :size="14" />
                Delete
              </button>
            </div>
          </div>
        </div>

        <div v-if="Object.keys(groupedSessions).length === 0 && !sessionStore.loading" class="text-center py-8 text-gray-400 text-sm">
          No conversations yet
        </div>
      </div>
    </div>

    <div class="p-2 border-t border-neutral-800">
      <button
        class="w-full flex items-center gap-3 px-2 py-2.5 rounded-lg hover:bg-neutral-800 transition-colors text-sm text-gray-300"
        @click="openSettings"
      >
        <Settings :size="18" />
        <span>Settings</span>
      </button>
    </div>
  </div>
</template>
