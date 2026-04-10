<script setup lang="ts">
import { onMounted } from 'vue'
import { useAppStore } from '@/stores/app'
import { apiService } from '@/services/api'
import AppLayout from '@/components/layout/AppLayout.vue'

const appStore = useAppStore()

onMounted(async () => {
  // Check API connection
  try {
    await apiService.health()
    appStore.setApiConnected(true)
  } catch (error) {
    appStore.setApiConnected(false)
  }
})
</script>

<template>
  <AppLayout />
</template>
