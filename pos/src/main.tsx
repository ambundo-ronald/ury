import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import AppErrorBoundary from './components/AppErrorBoundary'
import { initI18n } from './i18n'
import { initPrinting } from '@ury/core'
import { applyTheme } from './lib/theme'

// Before the first paint, so a dark screen never flashes white.
applyTheme()

initPrinting({ signKey: '' })

// A file from the previous build that's gone after a deploy: load the new one.
window.addEventListener('vite:preloadError', () => {
  const key = 'ury-pos-reloaded-after-deploy'
  if (!sessionStorage.getItem(key)) {
    sessionStorage.setItem(key, '1')
    window.location.reload()
  }
})

const render = () =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <AppErrorBoundary>
        <App />
      </AppErrorBoundary>
    </StrictMode>,
  )

// If the language file fails to load, still draw the POS (keys fall back)
// rather than leave a white screen.
initI18n()
  .catch((error) => console.error('Failed to load translations', error))
  .finally(render)
