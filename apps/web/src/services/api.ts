import axios from 'axios'

type DesktopBackendStatus = {
  url: string
  running: boolean
  managed: boolean
  repoRoot?: string | null
  lastError?: string | null
}

let apiBaseUrl = import.meta.env.VITE_API_BASE_URL || '/api'

const apiClient = axios.create({
  baseURL: apiBaseUrl,
  headers: {
    'Content-Type': 'application/json'
  }
})

function isTauriRuntime() {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
}

function setApiBaseUrl(nextUrl: string) {
  apiBaseUrl = nextUrl.replace(/\/$/, '')
  apiClient.defaults.baseURL = apiBaseUrl
}

// Types based on backend API
export interface Session {
  session_id: string
  created_at: string
  updated_at: string
  metadata: Record<string, unknown>
}

export interface Run {
  run_id: string
  session_id: string
  status: 'created' | 'running' | 'waiting_approval' | 'completed' | 'failed' | 'aborted'
  input_text: string
  mode: 'auto' | 'plan' | 'yolo'
  created_at: string
  updated_at: string
  final_output?: string | null
  error?: string | null
  composer_intents?: Record<string, unknown>
}

export interface EventRecord {
  event_id: string
  run_id: string
  session_id: string
  event_type: string
  created_at: string
  payload?: Record<string, unknown>
}

export interface TokenUsage {
  input_tokens: number
  output_tokens: number
  cached_tokens: number
}

export interface RunOutput {
  run: Run
  state: {
    run_id: string
    session_id: string
    iteration: number
    status: string
    final_output?: string | null
  }
}

export interface FileRecord {
  file_id: string
  session_id: string | null
  name: string
  content_type: string
  size: number
  storage_handle: string
  created_at: string
}

// API Service
export const apiService = {
  setApiBaseUrl,

  async initializeRuntime() {
    if (!isTauriRuntime()) {
      return null
    }
    const { invoke } = await import('@tauri-apps/api/core')
    const payload = await invoke<DesktopBackendStatus>('ensure_backend')
    if (payload.url) {
      setApiBaseUrl(payload.url)
    }
    return payload
  },

  // Health check
  async health() {
    const response = await apiClient.get('/health')
    return response.data
  },

  // Sessions
  async createSession(metadata: Record<string, unknown> = {}) {
    const response = await apiClient.post('/v1/sessions', { metadata })
    return response.data as Session
  },

  async listSessions() {
    const response = await apiClient.get('/v1/sessions')
    return response.data as Session[]
  },

  async deleteSession(sessionId: string) {
    await apiClient.delete(`/v1/sessions/${sessionId}`)
  },

  async listSessionRuns(sessionId: string) {
    const response = await apiClient.get(`/v1/sessions/${sessionId}/runs`)
    return response.data as Run[]
  },

  // Runs
  async createRun(params: {
    session_id: string
    input_text: string
    mode?: 'auto' | 'plan' | 'yolo'
    composer_intents?: Record<string, unknown>
    attachment_ids?: string[]
    confirm_plan?: boolean
    max_thinking_length?: number
  }) {
    const response = await apiClient.post('/v1/runs', params)
    return response.data as RunOutput
  },

  async getRun(runId: string) {
    const response = await apiClient.get(`/v1/runs/${runId}`)
    return response.data as Run
  },

  async getRunEvents(runId: string, stream = false) {
    const response = await apiClient.get(`/v1/runs/${runId}/events`, {
      params: { stream },
      headers: stream ? { Accept: 'text/event-stream' } : undefined
    })
    return response.data as EventRecord[]
  },

  async approveRun(runId: string, approved: boolean = true, operator = 'user') {
    const response = await apiClient.post(`/v1/runs/${runId}/approve`, {
      approved,
      operator
    })
    return response.data
  },

  async getRunMetrics(runId: string) {
    const response = await apiClient.get(`/v1/runs/${runId}/metrics`)
    return response.data
  },

  // Memory
  async searchMemory(query: string) {
    const response = await apiClient.post('/v1/memory/search', { query })
    return response.data
  },

  // Files
  async uploadFiles(files: File[], sessionId?: string) {
    const formData = new FormData()
    if (sessionId) {
      formData.append('session_id', sessionId)
    }
    files.forEach((file) => {
      formData.append('files', file)
    })
    const response = await apiClient.post('/v1/files', formData, {
      headers: { 'Content-Type': 'multipart/form-data' }
    })
    return response.data as FileRecord[]
  },

  async listFiles(sessionId?: string) {
    const response = await apiClient.get('/v1/files', {
      params: sessionId ? { session_id: sessionId } : undefined
    })
    return response.data as FileRecord[]
  },

  async getFileContent(fileId: string) {
    const response = await apiClient.get(`/v1/files/${fileId}/content`, {
      responseType: 'blob'
    })
    return response
  },

  // System status
  async getSystemStatus() {
    const response = await apiClient.get('/v1/system/status')
    return response.data
  }
}

// Event stream helper
export function createEventStream(
  runId: string,
  onMessage: (event: EventRecord) => void,
  onComplete?: () => void,
  onError?: (error: Error) => void
) {
  const eventSource = new EventSource(
    `${apiBaseUrl}/v1/runs/${runId}/events?stream=true`
  )

  eventSource.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data) as EventRecord
      onMessage(data)

      // Check if run is complete
      if (data.event_type === 'run_completed' || data.event_type === 'run_failed') {
        eventSource.close()
        onComplete?.()
      }
    } catch (e) {
      console.error('Failed to parse event:', e)
    }
  }

  eventSource.onerror = (error) => {
    console.error('EventSource error:', error)
    eventSource.close()
    onError?.(new Error('Event stream connection failed'))
  }

  return {
    close: () => eventSource.close()
  }
}
