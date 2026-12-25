import { useEffect, useRef } from 'react'
import { useBankingViewState } from '../../agent/BankingViewStateProvider'
import type { Transaction } from '../../data/fixture'
import { ListRow } from '../../components/ListRow'
import { IconBadge } from '../../components/IconBadge'
import { iconForCategory, type SpendingCategory } from '../../components/iconForCategory'
import { formatGBPFromPence } from '../../util/currency'
import { shortMonthForOffset } from '../../util/demoClock'
import { prefersReducedMotion } from '../../util/motion'
import { formatCategoryLabel } from '../../util/spendingViews'
import { usePersona } from '../../personas/PersonaProvider'

function formatSignedAmount(amountPence: number): string {
  if (amountPence < 0) {
    return `+${formatGBPFromPence(Math.abs(amountPence))}`
  }
  return formatGBPFromPence(amountPence)
}

interface Props {
  transaction: Transaction
  highlighted?: boolean
  autoScroll?: boolean
  subtitleBase?: string
  onClick?: () => void
}

export function TransactionRow({
  transaction,
  highlighted = false,
  autoScroll = true,
  subtitleBase,
  onClick,
}: Props) {
  const { id, vendor, category, amount_pence, is_subscription, is_anomaly, month_offset, day } =
    transaction
  const { demoDate } = usePersona()
  const { getVendorAnomalyStatus } = useBankingViewState()
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (
      autoScroll &&
      highlighted &&
      ref.current &&
      typeof ref.current.scrollIntoView === 'function'
    ) {
      ref.current.scrollIntoView({
        behavior: prefersReducedMotion() ? 'auto' : 'smooth',
        block: 'center',
      })
    }
  }, [autoScroll, highlighted])

  const isIncome = amount_pence < 0
  const styled = iconForCategory((isIncome ? 'income' : category) as SpendingCategory)
  const tone = highlighted ? 'gold' : styled.tone
  const wrapperClass = highlighted
    ? 'px-3 -mx-3 rounded-lg bg-[#fcf9f2] border border-brand-gold-text/45 transition-colors'
    : 'transition-colors'

  const rowAnomalyStatus = is_anomaly ? getVendorAnomalyStatus(vendor) : ''
  const statusBadge =
    rowAnomalyStatus === 'unrecognised'
      ? 'Not recognised'
      : rowAnomalyStatus === 'confirmed'
        ? 'Confirmed'
        : undefined

  const baseSubtitle =
    subtitleBase ??
    [
      formatCategoryLabel(category),
      `${day} ${shortMonthForOffset(demoDate, month_offset)}`,
      ...(is_subscription ? ['recurring'] : []),
    ].join(' · ')
  const resolvedSubtitle =
    is_anomaly && !statusBadge ? `${baseSubtitle} · flagged` : baseSubtitle

  const right = (
    <div className="text-right tabular-nums">
      <div
        className={
          'text-[0.9375rem] font-semibold ' +
          (isIncome ? 'text-brand-green' : 'text-brand-text')
        }
      >
        {formatSignedAmount(amount_pence)}
      </div>
      {statusBadge && (
        <div className="text-[0.6875rem] font-medium text-brand-gold-text">{statusBadge}</div>
      )}
    </div>
  )

  return (
    <div
      ref={ref}
      data-component-id={id}
      data-highlighted={highlighted ? 'true' : 'false'}
      className={wrapperClass}
    >
      <ListRow
        icon={<IconBadge icon={styled.icon} tone={tone} />}
        title={vendor}
        subtitle={resolvedSubtitle}
        right={right}
        onClick={onClick}
      />
    </div>
  )
}
