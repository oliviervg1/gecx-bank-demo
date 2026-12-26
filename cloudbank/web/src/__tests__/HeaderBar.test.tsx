import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { HeaderBar } from '../components/HeaderBar'
import { PersonaProvider } from '../personas/PersonaProvider'
import { BankingViewStateProvider } from '../agent/BankingViewStateProvider'
import { AgentContext, AgentProvider } from '../agent/AgentProvider'
import { makeStubAgent } from './testHelpers'

describe('HeaderBar', () => {
  it('renders the Cloudbank wordmark and the concierge pill', () => {
    render(
      <PersonaProvider>
        <BankingViewStateProvider>
          <AgentProvider>
            <HeaderBar />
          </AgentProvider>
        </BankingViewStateProvider>
      </PersonaProvider>,
    )
    expect(screen.getByText('Cloudbank')).toBeInTheDocument()
    expect(document.querySelector('button[type="button"]')).not.toBeNull()
  })

  it('renders the Stop speaking button beside the Speaking pill in mobile header when agentSpeaking', () => {
    const stopSpeaking = vi.fn()
    render(
      <AgentContext value={makeStubAgent({ phase: 'agentSpeaking', stopSpeaking })}>
        <HeaderBar onToggleConcierge={vi.fn()} conciergeOpen={false} />
      </AgentContext>,
    )
    expect(screen.getByRole('button', { name: 'Speaking' })).toBeInTheDocument()
    const stopBtn = screen.getByRole('button', { name: 'Stop speaking' })
    fireEvent.click(stopBtn)
    expect(stopSpeaking).toHaveBeenCalledTimes(1)
  })
})
