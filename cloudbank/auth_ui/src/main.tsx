import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { readBuildAuthUiConfig } from './config'
import './styles.css'

const rootElement = document.getElementById('root')
if (!rootElement) {
  throw new Error('Missing #root mount element')
}

const config = readBuildAuthUiConfig()

createRoot(rootElement).render(
  <StrictMode>
    <App config={config} />
  </StrictMode>,
)
