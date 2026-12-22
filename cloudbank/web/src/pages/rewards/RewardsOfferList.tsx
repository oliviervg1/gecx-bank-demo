import { ExternalLink } from 'lucide-react'
import type {
  RewardsCanonicalCategoryId,
  RewardsItemState,
  RewardsTravelMode,
} from '../../agent/protocol'
import {
  formatOfferBadge,
  formatTravelDuration,
  formatUkDistance,
  getRewardsCategoryLabel,
  resolveDisplayedHours,
  resolveMerchantMapsLink,
  type RewardsDayKey,
  type RewardsMerchant,
} from '../../data/rewardsCatalog'

interface RewardsOfferListProps {
  merchants: readonly RewardsMerchant[]
  itemsById: Record<string, RewardsItemState>
  manualDayKey?: RewardsDayKey
  availableCategories: readonly RewardsCanonicalCategoryId[]
  selectedCategories: readonly RewardsCanonicalCategoryId[]
  onToggleCategory: (category: RewardsCanonicalCategoryId | 'all') => void
  selectedMerchantId: string
  onSelectMerchant: (merchantId: string) => void
  travelMode: RewardsTravelMode
  cityDisplayName: string
}

export function RewardsOfferList({
  merchants,
  itemsById,
  manualDayKey,
  availableCategories,
  selectedCategories,
  onToggleCategory,
  selectedMerchantId,
  onSelectMerchant,
  travelMode,
  cityDisplayName,
}: RewardsOfferListProps) {
  const isAllActive = selectedCategories.length === 0

  return (
    <div className="pt-3" data-testid="rewards-nearby-panel">
      {/* Multi-select category filter row showing All + categories present in the active city */}
      <div
        role="group"
        aria-label="Filter local rewards by category"
        className="flex flex-wrap gap-1.5 pb-3 border-b border-brand-divider"
      >
        <button
          type="button"
          aria-pressed={isAllActive}
          onClick={() => onToggleCategory('all')}
          className={
            'min-h-11 px-3 py-2 rounded-full border text-[0.75rem] font-medium transition-colors ' +
            (isAllActive
              ? 'border-brand-green bg-brand-green text-white'
              : 'border-brand-border-strong bg-white text-brand-text hover:border-brand-green')
          }
        >
          All
        </button>
        {availableCategories.map((catId) => {
          const active = selectedCategories.includes(catId)
          return (
            <button
              key={catId}
              type="button"
              data-category-id={catId}
              aria-pressed={active}
              onClick={() => onToggleCategory(catId)}
              className={
                'min-h-11 px-3 py-2 rounded-full border text-[0.75rem] font-medium transition-colors ' +
                (active
                  ? 'border-brand-green bg-brand-green text-white'
                  : 'border-brand-border-strong bg-white text-brand-text hover:border-brand-green')
              }
            >
              {getRewardsCategoryLabel(catId)}
            </button>
          )
        })}
      </div>

      {merchants.length === 0 ? (
        <div className="py-6 text-[0.875rem] text-brand-muted">
          No participating venues match this filter in {cityDisplayName} right now. Choose another
          category or city above.
        </div>
      ) : (
        <ol
          aria-label="Local rewards offers"
          className="list-none m-0 p-0 divide-y divide-brand-divider border-b border-brand-divider"
        >
          {merchants.map((merchant, idx) => {
            const live = itemsById[merchant.id]
            const selected = merchant.id === selectedMerchantId
            const approx = live?.distance_status === 'approximate'
            const mapsLink = resolveMerchantMapsLink(merchant, live, travelMode)
            const hoursLine = resolveDisplayedHours(merchant, live, manualDayKey)

            return (
              <li
                key={merchant.id}
                data-testid={`rewards-offer-row-${merchant.id}`}
                className={
                  'py-3.5 transition-colors ' +
                  (selected ? 'bg-[#faf9f6] -mx-2 px-2 rounded-lg' : '')
                }
              >
                <div className="flex items-start justify-between gap-2.5">
                  <button
                    type="button"
                    aria-pressed={selected}
                    onClick={() => onSelectMerchant(merchant.id)}
                    className="min-h-11 flex-1 min-w-0 text-left py-0.5"
                  >
                    <div className="flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="w-5 h-5 rounded-full bg-brand-green text-white text-[0.6875rem] font-bold inline-flex items-center justify-center shrink-0"
                      >
                        {idx + 1}
                      </span>
                      <span
                        data-testid="rewards-offer-name"
                        className="text-[0.9375rem] font-semibold text-brand-text truncate"
                      >
                        {merchant.name}
                      </span>
                    </div>

                    <div className="mt-1 pl-7 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[0.75rem] text-brand-muted">
                      <span>{merchant.neighbourhood}</span>
                      <span aria-hidden="true">·</span>
                      <span>{getRewardsCategoryLabel(merchant.category)}</span>
                      {live && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="font-medium text-brand-text tabular-nums">
                            {formatUkDistance(live.distance_meters, approx)} ·{' '}
                            {formatTravelDuration(live.duration_minutes, travelMode, approx)}
                          </span>
                        </>
                      )}
                    </div>

                    <div className="mt-1.5 pl-7 flex flex-wrap items-baseline gap-x-2 gap-y-1">
                      <span
                        data-testid="rewards-offer-badge"
                        className="text-[0.8125rem] font-semibold text-brand-green"
                      >
                        {formatOfferBadge(merchant)}
                      </span>
                      <span className="text-[0.8125rem] text-brand-text">
                        {merchant.offer_title}
                      </span>
                    </div>

                    <div className="mt-1 pl-7 text-[0.75rem] text-brand-muted">
                      {hoursLine}
                    </div>
                  </button>

                  <a
                    href={mapsLink.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="min-h-11 inline-flex items-center gap-1 px-3 py-2 rounded-lg border border-brand-border-strong bg-white text-[0.75rem] font-semibold text-brand-green hover:border-brand-green shrink-0"
                  >
                    <span>{mapsLink.label}</span>
                    <span className="sr-only">
                      {' '}
                      {mapsLink.label === 'Directions' ? 'to' : 'for'} {merchant.name}
                    </span>
                    <ExternalLink size={12} aria-hidden="true" />
                  </a>
                </div>
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}
