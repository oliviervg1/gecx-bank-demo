import { CloudSun, ExternalLink, Footprints } from 'lucide-react'
import type {
  RewardsItemState,
  RewardsItineraryLegState,
  RewardsWeatherState,
} from '../../agent/protocol'
import {
  ITINERARY_SLOT_LABELS,
  estimateCombinedSavingsPence,
  formatOfferDetail,
  formatTravelDuration,
  formatUkDistance,
  resolveDisplayedHours,
  resolveMerchantMapsLink,
  type RewardsMerchant,
} from '../../data/rewardsCatalog'
import { formatGBPFromPence } from '../../util/currency'

interface RewardsItineraryViewProps {
  stops: readonly RewardsMerchant[]
  itemsById: Record<string, RewardsItemState>
  legs: readonly RewardsItineraryLegState[]
  weather: RewardsWeatherState | null
  selectedMerchantId: string
  onSelectMerchant: (merchantId: string) => void
  sampleOffers: boolean
  cityDisplayName: string
}

export function RewardsItineraryView({
  stops,
  itemsById,
  legs,
  weather,
  selectedMerchantId,
  onSelectMerchant,
  sampleOffers,
  cityDisplayName,
}: RewardsItineraryViewProps) {
  const openStops = stops.filter((stop) => itemsById[stop.id]?.hours_status !== 'closed')
  const combinedSavingsPence = estimateCombinedSavingsPence(openStops)

  const legByPair = new Map<string, RewardsItineraryLegState>()
  for (const leg of legs) {
    legByPair.set(`${leg.from_id}->${leg.to_id}`, leg)
  }

  let totalWalkMinutes = 0
  let matchedLegCount = 0
  let anyApproxLeg = false
  for (let i = 0; i < stops.length - 1; i++) {
    const cur = stops[i]
    const nxt = stops[i + 1]
    if (!cur || !nxt) continue
    const leg = legByPair.get(`${cur.id}->${nxt.id}`)
    if (leg) {
      matchedLegCount += 1
      totalWalkMinutes += leg.duration_minutes
      if (leg.distance_status === 'approximate') anyApproxLeg = true
    }
  }
  const hasCompleteLegCoverage = stops.length >= 2 && matchedLegCount === stops.length - 1

  return (
    <div className="pt-3" data-testid="rewards-itinerary-panel">
      {/* Weekend weather row: rendered strictly when live forecast is present, never invented. */}
      {weather && (
        <div
          data-testid="rewards-weather-strip"
          className="pb-3 mb-3 border-b border-brand-divider flex items-start gap-2.5 text-[0.8125rem] text-brand-text"
        >
          <CloudSun
            size={16}
            aria-hidden="true"
            className="text-brand-gold-text shrink-0 mt-0.5"
          />
          <div className="min-w-0 leading-snug">
            <span className="font-semibold">{weather.date_label} forecast:</span>{' '}
            <span>
              {weather.summary}, {weather.is_daily_high ? `high ${weather.temp_c}°C` : `${weather.temp_c}°C`} (
              {weather.rain_chance_pct}% {weather.precip_type ?? 'precipitation'} chance).
            </span>{' '}
            <span className="text-brand-muted">{weather.indoor_hint}</span>
          </div>
        </div>
      )}

      {stops.length === 0 ? (
        <div className="py-6 text-[0.875rem] text-brand-muted">
          No weekend itinerary stops are listed in {cityDisplayName} right now. Choose another city
          above or ask the concierge.
        </div>
      ) : (
        <>
          <ol
            aria-label="Weekend local high street itinerary"
            className="list-none m-0 p-0 divide-y divide-brand-divider border-b border-brand-divider"
          >
            {stops.map((stop, idx) => {
              const live = itemsById[stop.id]
              const selected = stop.id === selectedMerchantId
              const nextStop = stops[idx + 1]
              const legToNext = nextStop ? legByPair.get(`${stop.id}->${nextStop.id}`) : undefined
              // Itinerary stops always use walking directions for inter-stop navigation.
              const mapsLink = resolveMerchantMapsLink(stop, live, 'WALK')
              const hoursLine = resolveDisplayedHours(stop, live, 'itinerary')

              return (
                <li
                  key={stop.id}
                  data-testid={`rewards-itinerary-stop-${stop.id}`}
                  className={
                    'py-3.5 transition-colors ' +
                    (selected ? 'bg-[#faf9f6] -mx-2 px-2 rounded-lg' : '')
                  }
                >
                  <div className="flex items-start justify-between gap-2.5">
                    <button
                      type="button"
                      aria-pressed={selected}
                      onClick={() => onSelectMerchant(stop.id)}
                      className="min-h-11 flex-1 min-w-0 text-left py-0.5"
                    >
                      <div className="flex items-center gap-2">
                        <span
                          aria-hidden="true"
                          className="w-5 h-5 rounded-full bg-brand-green text-white text-[0.6875rem] font-bold inline-flex items-center justify-center shrink-0"
                        >
                          {idx + 1}
                        </span>
                        <span className="text-[0.6875rem] font-semibold uppercase tracking-[0.06em] text-brand-muted">
                          {ITINERARY_SLOT_LABELS[stop.itinerary_slot]}
                        </span>
                      </div>

                      <div className="mt-1 pl-7 text-[0.9375rem] font-semibold text-brand-text">
                        {stop.name}
                      </div>

                      <div className="mt-0.5 pl-7 text-[0.75rem] text-brand-muted">
                        {stop.address}, {stop.postcode}
                      </div>

                      <div className="mt-1.5 pl-7 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                        <span className="text-[0.8125rem] font-semibold text-brand-green">
                          {formatOfferDetail(stop)}
                        </span>
                        {sampleOffers && (
                          <span className="text-[0.6875rem] font-medium text-brand-gold-text">
                            Sample offer (illustrative, not redeemable)
                          </span>
                        )}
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
                        {mapsLink.label === 'Directions' ? 'to' : 'for'} {stop.name}
                      </span>
                      <ExternalLink size={12} aria-hidden="true" />
                    </a>
                  </div>

                  {legToNext && nextStop && (
                    <div
                      data-testid={`rewards-leg-${stop.id}-${nextStop.id}`}
                      className="mt-2.5 pl-7 flex items-center gap-1.5 text-[0.75rem] text-brand-muted tabular-nums"
                    >
                      <Footprints size={13} aria-hidden="true" className="text-brand-green shrink-0" />
                      <span>
                        Next stop:{' '}
                        {formatTravelDuration(
                          legToNext.duration_minutes,
                          'WALK',
                          legToNext.distance_status === 'approximate',
                        )}{' '}
                        ({formatUkDistance(
                          legToNext.distance_meters,
                          legToNext.distance_status === 'approximate',
                        )})
                      </span>
                    </div>
                  )}
                </li>
              )
            })}
          </ol>

          {/* Editorial summary footer */}
          <div
            data-testid="rewards-itinerary-summary"
            className="pt-3.5 pb-2 flex flex-wrap items-baseline justify-between gap-2 text-[0.8125rem] tabular-nums"
          >
            <span className="text-brand-muted">
              {hasCompleteLegCoverage ? (
                <>
                  Total walking:{' '}
                  <strong className="font-semibold text-brand-text">
                    {formatTravelDuration(totalWalkMinutes, 'WALK', anyApproxLeg)}
                  </strong>
                </>
              ) : (
                `${stops.length} local ${stops.length === 1 ? 'stop' : 'stops'} in ${cityDisplayName}`
              )}
            </span>
            <span className="text-brand-muted">
              Estimated {sampleOffers ? 'sample savings' : 'savings'}:{' '}
              <strong className="font-semibold text-brand-green">
                ~{formatGBPFromPence(combinedSavingsPence)}
              </strong>
            </span>
          </div>
        </>
      )}
    </div>
  )
}
