import { LogOut } from 'lucide-react'
import { getIapSignOutHref, useAgentOptional } from '../agent/AgentProvider'

interface IapSignOutLinkProps {
  testId?: string
  variant?: 'header' | 'banner' | 'inline'
}

export function IapSignOutLink({
  testId = 'iap-signout-link',
  variant = 'header',
}: IapSignOutLinkProps = {}) {
  const agent = useAgentOptional()
  const href = getIapSignOutHref(agent?.authMode)
  if (!href) return null

  if (variant === 'inline') {
    return (
      <a
        href={href}
        data-testid={testId}
        className="min-h-8 px-2 inline-flex items-center font-medium text-brand-muted hover:text-brand-text hover:underline"
      >
        Sign out
      </a>
    )
  }

  if (variant === 'banner') {
    return (
      <a
        href={href}
        data-testid={testId}
        className="min-h-9 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-brand-border-strong bg-white text-[0.8125rem] font-medium text-brand-muted hover:text-brand-text hover:bg-[#faf9f6] transition-colors"
      >
        <LogOut size={14} aria-hidden="true" />
        <span>Sign out</span>
      </a>
    )
  }

  return (
    <a
      href={href}
      data-testid={testId}
      className="min-h-9 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-brand-border-strong bg-white text-[0.75rem] font-medium text-brand-muted hover:text-brand-text hover:bg-[#faf9f6]"
    >
      <LogOut size={14} aria-hidden="true" />
      <span>Sign out</span>
    </a>
  )
}
