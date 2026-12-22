import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { createCiapAuthController } from './ciapClient'
import { readBuildAuthUiConfig } from './config'
import './styles.css'

const rootElement = document.getElementById('root')
if (!rootElement) {
  throw new Error('Missing #root mount element')
}

const config = readBuildAuthUiConfig()
const authController = createCiapAuthController(config)

createRoot(rootElement).render(
  <StrictMode>
    <App config={config} controller={authController} />
  </StrictMode>,
)
