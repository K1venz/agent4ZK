<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useAppStore } from '@/stores/app'
import ChatSidebar from './ChatSidebar.vue'
import ChatArea from './ChatArea.vue'

const appStore = useAppStore()

const sidebarWidth = ref(260)
const isResizing = ref(false)

function startResize(_e: MouseEvent) {
  isResizing.value = true
  document.addEventListener('mousemove', onResize)
  document.addEventListener('mouseup', stopResize)
}

function onResize(e: MouseEvent) {
  if (!isResizing.value) return
  const newWidth = Math.max(180, Math.min(400, e.clientX))
  sidebarWidth.value = newWidth
}

function stopResize() {
  isResizing.value = false
  document.removeEventListener('mousemove', onResize)
  document.removeEventListener('mouseup', stopResize)
}

onMounted(() => {
  appStore.init()
})

onUnmounted(() => {
  stopResize()
})
</script>

<template>
  <div class="flex h-full w-full bg-white dark:bg-black">
    <Transition name="sidebar">
      <ChatSidebar
        v-if="appStore.sidebarOpen"
        :style="{ width: `${sidebarWidth}px` }"
        @close="appStore.setSidebarOpen(false)"
      />
    </Transition>

    <div
      v-if="appStore.sidebarOpen"
      class="w-1 cursor-col-resize hover:bg-neutral-700/50 transition-colors z-10 shrink-0"
      @mousedown="startResize"
    />

    <ChatArea
      class="flex-1 min-w-0"
      :sidebar-open="appStore.sidebarOpen"
      @toggle-sidebar="appStore.toggleSidebar"
    />
  </div>
</template>

<style scoped>
.sidebar-enter-active,
.sidebar-leave-active {
  transition: all 0.25s ease;
}

.sidebar-enter-from,
.sidebar-leave-to {
  width: 0;
  opacity: 0;
  margin-left: -260px;
}
</style>
