import { Home, BarChart3, PiggyBank, Building2, MapPin, User } from 'lucide-react'
import type { ComponentType } from 'react'
import type { LucideProps } from 'lucide-react'
import { usePage, type PageId } from '../pages/PageProvider'

interface Tab {
  id: PageId
  label: string
  icon: ComponentType<LucideProps>
}

const TABS: Tab[] = [
  { id: 'home', label: 'Home', icon: Home },
  { id: 'spending', label: 'Spending', icon: BarChart3 },
  { id: 'savings', label: 'Savings', icon: PiggyBank },
  { id: 'mortgage', label: 'Mortgage', icon: Building2 },
  { id: 'rewards', label: 'Rewards', icon: MapPin },
  { id: 'profile', label: 'Profile', icon: User },
]

export function TabBar() {
  const { page, navigateTo } = usePage()
  return (
    <nav
      aria-label="Primary banking navigation"
      className="flex items-stretch border-t border-brand-divider bg-white"
    >
      {TABS.map(({ id, label, icon: Icon }) => {
        const active = page === id
        return (
          <button
            key={id}
            type="button"
            aria-current={active ? 'page' : undefined}
            data-active={active}
            onClick={() => navigateTo(id)}
            className="min-h-11 min-w-0 flex-1 flex flex-col items-center justify-center gap-1 px-0.5 pt-2.5 pb-2.5 relative transition-colors"
          >
            {active && (
              <span className="absolute top-0 left-1/2 -translate-x-1/2 w-7 h-[2px] bg-brand-green" />
            )}
            <Icon
              size={18}
              strokeWidth={active ? 2 : 1.75}
              aria-hidden="true"
              className={active ? 'text-brand-green' : 'text-brand-muted'}
            />
            <span
              className={
                'text-[0.625rem] leading-none truncate max-w-full ' +
                (active ? 'text-brand-green font-semibold' : 'text-brand-muted')
              }
            >
              {label}
            </span>
          </button>
        )
      })}
    </nav>
  )
}
