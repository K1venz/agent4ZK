<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft } from 'lucide-vue-next'
import { useAppStore } from '@/stores/app'

const router = useRouter()
const appStore = useAppStore()

const settings = ref({
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL || '/api',
  fontSize: appStore.preferences.fontSize,
  model: appStore.preferences.model
})

function goBack() {
  router.back()
}

function saveSettings() {
  appStore.updatePreference('fontSize', settings.value.fontSize)
  appStore.updatePreference('model', settings.value.model)
  // Save to localStorage or backend
  localStorage.setItem('agent4zk-settings', JSON.stringify(settings.value))
}
</script>

<template>
  <div class="h-full flex flex-col bg-white dark:bg-dark-bg">
    <!-- Header -->
    <div class="h-14 border-b border-gray-200 dark:border-dark-border flex items-center px-4 gap-4">
      <button
        class="p-2 rounded-lg hover:bg-gray-100 dark:hover:bg-dark-hover transition-colors"
        @click="goBack"
      >
        <ArrowLeft :size="20" />
      </button>
      <h1 class="font-semibold text-gray-900 dark:text-dark-text">Settings</h1>
    </div>

    <!-- Content -->
    <div class="flex-1 overflow-y-auto">
      <div class="max-w-2xl mx-auto py-8 px-4 space-y-8">
        <!-- API Settings -->
        <section>
          <h2 class="text-lg font-medium text-gray-900 dark:text-dark-text mb-4">API Settings</h2>
          <div class="space-y-4">
            <div>
              <label class="block text-sm font-medium text-gray-700 dark:text-dark-muted mb-2">
                API Base URL
              </label>
              <input
                v-model="settings.apiBaseUrl"
                type="text"
                class="w-full px-3 py-2 rounded-lg border border-gray-200 dark:border-dark-border bg-white dark:bg-dark-panel text-gray-900 dark:text-dark-text focus:ring-2 focus:ring-accent focus:border-transparent"
                placeholder="http://localhost:8000"
              />
            </div>
            <div class="flex items-center gap-2 text-sm text-gray-500 dark:text-dark-muted">
              <div class="w-2 h-2 rounded-full" :class="appStore.apiConnected ? 'bg-green-500' : 'bg-red-500'" />
              {{ appStore.apiConnected ? 'Connected' : 'Disconnected' }}
            </div>
          </div>
        </section>

        <!-- Model Settings -->
        <section>
          <h2 class="text-lg font-medium text-gray-900 dark:text-dark-text mb-4">Model Settings</h2>
          <div class="space-y-4">
            <div>
              <label class="block text-sm font-medium text-gray-700 dark:text-dark-muted mb-2">
                Default Model
              </label>
              <select
                v-model="settings.model"
                class="w-full px-3 py-2 rounded-lg border border-gray-200 dark:border-dark-border bg-white dark:bg-dark-panel text-gray-900 dark:text-dark-text focus:ring-2 focus:ring-accent focus:border-transparent"
              >
                <option value="gpt-4">GPT-4</option>
                <option value="gpt-3.5-turbo">GPT-3.5 Turbo</option>
                <option value="claude-3-opus">Claude 3 Opus</option>
              </select>
            </div>
          </div>
        </section>

        <!-- Appearance -->
        <section>
          <h2 class="text-lg font-medium text-gray-900 dark:text-dark-text mb-4">Appearance</h2>
          <div class="space-y-4">
            <div>
              <label class="block text-sm font-medium text-gray-700 dark:text-dark-muted mb-2">
                Font Size (px)
              </label>
              <input
                v-model.number="settings.fontSize"
                type="number"
                min="12"
                max="20"
                class="w-full px-3 py-2 rounded-lg border border-gray-200 dark:border-dark-border bg-white dark:bg-dark-panel text-gray-900 dark:text-dark-text focus:ring-2 focus:ring-accent focus:border-transparent"
              />
            </div>
            <div>
              <label class="block text-sm font-medium text-gray-700 dark:text-dark-muted mb-2">
                Theme
              </label>
              <button
                class="px-4 py-2 rounded-lg border border-gray-200 dark:border-dark-border bg-white dark:bg-dark-panel hover:bg-gray-50 dark:hover:bg-dark-hover transition-colors"
                @click="appStore.toggleDarkMode()"
              >
                {{ appStore.darkMode ? 'Switch to Light' : 'Switch to Dark' }}
              </button>
            </div>
          </div>
        </section>

        <!-- Save Button -->
        <div class="pt-4 border-t border-gray-200 dark:border-dark-border">
          <button
            class="px-6 py-2 bg-accent hover:bg-accent-hover text-white font-medium rounded-lg transition-colors"
            @click="saveSettings"
          >
            Save Settings
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
