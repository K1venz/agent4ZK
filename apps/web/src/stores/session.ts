import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { apiService, type Session, type Run } from '@/services/api'

export const useSessionStore = defineStore('session', () => {
  // State
  const sessions = ref<Session[]>([])
  const currentSessionId = ref<string | null>(null)
  const currentRuns = ref<Run[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)

  // Computed
  const currentSession = computed(() =>
    sessions.value.find((s) => s.session_id === currentSessionId.value) || null
  )

  // Actions
  async function loadSessions() {
    loading.value = true
    error.value = null
    try {
      sessions.value = await apiService.listSessions()
    } catch (e) {
      error.value = 'Failed to load sessions'
      console.error(e)
    } finally {
      loading.value = false
    }
  }

  async function createSession(metadata: Record<string, unknown> = {}) {
    loading.value = true
    error.value = null
    try {
      const session = await apiService.createSession(metadata)
      sessions.value.unshift(session)
      currentSessionId.value = session.session_id
      return session
    } catch (e) {
      error.value = 'Failed to create session'
      console.error(e)
      throw e
    } finally {
      loading.value = false
    }
  }

  async function deleteSession(sessionId: string) {
    loading.value = true
    error.value = null
    try {
      await apiService.deleteSession(sessionId)
      sessions.value = sessions.value.filter((s) => s.session_id !== sessionId)
      if (currentSessionId.value === sessionId) {
        currentSessionId.value = null
        currentRuns.value = []
      }
    } catch (e) {
      error.value = 'Failed to delete session'
      console.error(e)
      throw e
    } finally {
      loading.value = false
    }
  }

  function setCurrentSession(sessionId: string | null) {
    currentSessionId.value = sessionId
    if (sessionId) {
      loadSessionRuns(sessionId)
    } else {
      currentRuns.value = []
    }
  }

  async function loadSessionRuns(sessionId: string) {
    loading.value = true
    error.value = null
    try {
      currentRuns.value = await apiService.listSessionRuns(sessionId)
    } catch (e) {
      error.value = 'Failed to load runs'
      console.error(e)
    } finally {
      loading.value = false
    }
  }

  function addRun(run: Run) {
    currentRuns.value.push(run)
  }

  function updateRun(run: Run) {
    const index = currentRuns.value.findIndex((r) => r.run_id === run.run_id)
    if (index !== -1) {
      currentRuns.value[index] = run
    } else {
      currentRuns.value.push(run)
    }
  }

  return {
    // State
    sessions,
    currentSessionId,
    currentRuns,
    currentSession,
    loading,
    error,
    // Actions
    loadSessions,
    createSession,
    deleteSession,
    setCurrentSession,
    loadSessionRuns,
    addRun,
    updateRun
  }
})
