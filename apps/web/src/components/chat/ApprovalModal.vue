<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch } from 'vue'
import { apiService, type Run, type EventRecord } from '@/services/api'
import { X, Check, AlertTriangle } from 'lucide-vue-next'

const props = defineProps<{
  runId: string | null
}>()

const emit = defineEmits<{
  approve: [runId: string, approved: boolean]
  close: []
}>()

const run = ref<Run | null>(null)
const events = ref<EventRecord[]>([])
const loading = ref(false)

async function loadRunData() {
  if (!props.runId) return

  loading.value = true
  try {
    const [runData, eventsData] = await Promise.all([
      apiService.getRun(props.runId),
      apiService.getRunEvents(props.runId)
    ])
    run.value = runData
    events.value = eventsData
  } catch (error) {
    console.error('Failed to load run data:', error)
  } finally {
    loading.value = false
  }
}

function handleApprove(approved: boolean) {
  if (props.runId) {
    emit('approve', props.runId, approved)
  }
}

watch(() => props.runId, loadRunData, { immediate: true })

function handleEscape(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    emit('close')
  }
}

onMounted(() => {
  document.addEventListener('keydown', handleEscape)
})

onUnmounted(() => {
  document.removeEventListener('keydown', handleEscape)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="modal">
      <div
        v-if="runId"
        class="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-sm"
        @click.self="emit('close')"
      >
        <div class="bg-white dark:bg-dark-panel rounded-2xl shadow-xl max-w-lg w-full max-h-[80vh] overflow-hidden flex flex-col">
          <div class="flex items-center justify-between p-4 border-b border-gray-200 dark:border-dark-border">
            <div class="flex items-center gap-2">
              <div class="w-10 h-10 rounded-full bg-amber-100 dark:bg-amber-900/30 flex items-center justify-center">
                <AlertTriangle :size="20" class="text-amber-600 dark:text-amber-500" />
              </div>
              <div>
                <h2 class="font-semibold text-gray-900 dark:text-dark-text">Action Required</h2>
                <p class="text-sm text-gray-500 dark:text-dark-muted">Please review and approve</p>
              </div>
            </div>
            <button
              class="p-2 hover:bg-gray-100 dark:hover:bg-dark-hover rounded-lg transition-colors"
              @click="emit('close')"
            >
              <X :size="20" />
            </button>
          </div>

          <div class="flex-1 overflow-y-auto p-4">
            <div v-if="loading" class="flex items-center justify-center py-8">
              <div class="text-gray-500">Loading...</div>
            </div>
            <div v-else class="space-y-4">
              <div>
                <h3 class="text-sm font-medium text-gray-700 dark:text-dark-muted mb-2">Request</h3>
                <div class="bg-gray-100 dark:bg-dark-bg rounded-lg p-3 text-sm">
                  {{ run?.input_text }}
                </div>
              </div>

              <div>
                <h3 class="text-sm font-medium text-gray-700 dark:text-dark-muted mb-2">Pending Actions</h3>
                <div class="space-y-2">
                  <div
                    v-for="event in events.filter(e => e.event_type === 'APPROVAL_REQUESTED')"
                    :key="event.event_id"
                    class="bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg p-3"
                  >
                    <div class="flex items-start gap-2">
                      <AlertTriangle :size="16" class="text-amber-600 dark:text-amber-500 mt-0.5 shrink-0" />
                      <div class="text-sm">
                        <div class="font-medium text-amber-800 dark:text-amber-400">
                          {{ event.payload?.description || 'Action requires approval' }}
                        </div>
                        <div v-if="event.payload?.details" class="mt-1 text-amber-700 dark:text-amber-500/80">
                          {{ event.payload.details }}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div class="bg-gray-100 dark:bg-dark-bg rounded-lg p-3 text-sm text-gray-600 dark:text-dark-muted">
                <strong>⚠️ Warning:</strong> This action may modify files, run commands, or make external requests.
              </div>
            </div>
          </div>

          <div class="flex items-center justify-end gap-3 p-4 border-t border-gray-200 dark:border-dark-border">
            <button
              class="px-4 py-2 text-sm font-medium text-gray-700 dark:text-dark-muted hover:bg-gray-100 dark:hover:bg-dark-hover rounded-lg transition-colors"
              @click="handleApprove(false)"
            >
              Reject
            </button>
            <button
              class="px-4 py-2 text-sm font-medium text-white bg-accent hover:bg-accent-hover rounded-lg transition-colors flex items-center gap-2"
              @click="handleApprove(true)"
            >
              <Check :size="16" />
              Approve & Continue
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.modal-enter-active,
.modal-leave-active {
  transition: all 0.2s ease;
}

.modal-enter-from,
.modal-leave-to {
  opacity: 0;
  transform: scale(0.95);
}
</style>
