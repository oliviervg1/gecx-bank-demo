import {
  createContext,
  use,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'

export const ALL_PAGES = [
  'home',
  'spending',
  'savings',
  'mortgage',
  'rewards',
  'profile',
] as const
export type PageId = (typeof ALL_PAGES)[number]

export const PAGE_TITLES: Record<PageId, string> = {
  home: 'Cloudbank — Home',
  spending: 'Cloudbank — Spending',
  savings: 'Cloudbank — Savings',
  mortgage: 'Cloudbank — Mortgage',
  rewards: 'Cloudbank — Local Rewards',
  profile: 'Cloudbank — Profile',
}

interface PageContextValue {
  page: PageId
  navigateTo: (id: PageId) => void
}

export const PageContext = createContext<PageContextValue | null>(null)

export function PageProvider({ children }: { children: ReactNode }) {
  const [page, setPage] = useState<PageId>('home')

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.title = PAGE_TITLES[page]
    }
  }, [page])

  const navigateTo = useCallback((id: PageId) => {
    if (!ALL_PAGES.includes(id)) return
    setPage(id)
  }, [])

  const value = useMemo<PageContextValue>(() => ({ page, navigateTo }), [page, navigateTo])

  return <PageContext value={value}>{children}</PageContext>
}

export function usePage(): PageContextValue {
  const ctx = use(PageContext)
  if (!ctx) throw new Error('usePage must be used within <PageProvider>')
  return ctx
}

export function usePageOptional(): PageContextValue | null {
  return use(PageContext)
}
