import { defineStore } from 'pinia'
import { ref } from 'vue'

export const useAppStore = defineStore('app', () => {
  // UI State
  const sidebarOpen = ref(true)
  const darkMode = ref(true)
  const sidebarCollapsed = ref(false)
  const apiConnected = ref(false)

  // User preferences
  const preferences = ref({
    fontSize: 14,
    model: 'gpt-4',
    language: 'zh-CN'
  })

  // Actions
  function toggleSidebar() {
    sidebarOpen.value = !sidebarOpen.value
  }

  function setSidebarOpen(open: boolean) {
    sidebarOpen.value = open
  }

  function toggleDarkMode() {
    darkMode.value = !darkMode.value
    updateTheme()
  }

  function updateTheme() {
    if (darkMode.value) {
      document.documentElement.classList.add('dark')
    } else {
      document.documentElement.classList.remove('dark')
    }
  }

  function setApiConnected(connected: boolean) {
    apiConnected.value = connected
  }

  function updatePreference<K extends keyof typeof preferences.value>(
    key: K,
    value: typeof preferences.value[K]
  ) {
    preferences.value[key] = value
  }

  // Initialize theme
  function init() {
    updateTheme()
  }

  return {
    // State
    sidebarOpen,
    darkMode,
    sidebarCollapsed,
    apiConnected,
    preferences,
    // Actions
    toggleSidebar,
    setSidebarOpen,
    toggleDarkMode,
    setApiConnected,
    updatePreference,
    init
  }
})
