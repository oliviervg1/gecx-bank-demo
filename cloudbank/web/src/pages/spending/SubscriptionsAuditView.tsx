import { useMemo } from 'react'
import { useFixture } from '../../data/useFixture'
import { usePersona } from '../../personas/PersonaProvider'
import { useBankingViewState } from '../../agent/BankingViewStateProvider'
import { SectionLabel } from '../../components/BankingPrimitives'
import { SpendingHeader } from './SpendingHeader'
import { TransactionRow } from './TransactionRow'
import type { Transaction } from '../../data/fixture'
import { formatGBPFromPence } from '../../util/currency'
import { shortMonthForOffset } from '../../util/demoClock'
import { subscriptionsView, vendorsEqual } from '../../util/spendingViews'

const EMPTY: Transaction[] = []

export function SubscriptionsAuditView() {
  const fixture = useFixture()
  const { demoDate } = usePersona()
  const {
    spending: { period, highlightVendor },
  } = useBankingViewState()
  const transactions = fixture?.transactions ?? EMPTY

  const { items: subs, total_pence, monthName } = useMemo(
    () => subscriptionsView(transactions, period, demoDate),
    [transactions, period, demoDate],
  )

  return (
    <div className="pb-6">
      <SpendingHeader breadcrumb="Subscriptions" />

      <div className="py-4 border-b border-brand-divider">
        <SectionLabel weight="medium">
          {monthName} Recurring Subscriptions &amp; Bills
        </SectionLabel>
        <div className="text-[1.75rem] font-bold text-brand-text mt-1 leading-none tabular-nums">
          {formatGBPFromPence(total_pence)}
        </div>
        <div className="text-[0.8125rem] text-brand-muted mt-1">
          {subs.length} recurring {subs.length === 1 ? 'charge' : 'charges'}
        </div>
      </div>

      <ul className="list-none m-0 p-0 mt-4 divide-y divide-brand-divider border-t border-b border-brand-divider">
        {subs.map((t) => {
          const isHighlighted = highlightVendor
            ? vendorsEqual(t.vendor, highlightVendor)
            : Boolean(t.is_anomaly)
          const kind = t.category === 'bills' ? 'Direct Debit' : 'Subscription'
          const dateStr = `${t.day} ${shortMonthForOffset(demoDate, t.month_offset)}`
          return (
            <li key={t.id}>
              <TransactionRow
                transaction={t}
                highlighted={isHighlighted}
                subtitleBase={`${kind} · ${dateStr}`}
              />
            </li>
          )
        })}
      </ul>
    </div>
  )
}
