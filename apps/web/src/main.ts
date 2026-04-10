import { createApp } from 'vue'
import { createPinia } from 'pinia'
import router from './router'
import App from './App.vue'
import { apiService } from './services/api'
import './styles/main.css'

async function bootstrap() {
  try {
    await apiService.initializeRuntime()
  } catch (error) {
    console.error('Failed to initialize desktop runtime:', error)
  }

  const app = createApp(App)

  app.use(createPinia())
  app.use(router)

  app.mount('#app')
}

void bootstrap()
