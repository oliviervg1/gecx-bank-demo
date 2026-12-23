import { useEffect, useMemo, useState } from 'react'
import { MapPin } from 'lucide-react'
import type {
  RewardsArrivalLegState,
  RewardsItineraryLegState,
  RewardsTravelMode,
  RewardsViewId,
} from '../../agent/protocol'
import type { RewardsMerchant } from '../../data/rewardsCatalog'

interface RewardsMapProps {
  merchants: readonly RewardsMerchant[]
  mode: RewardsViewId
  travelMode: RewardsTravelMode
  arrivalLeg: RewardsArrivalLegState | null
  itineraryLegs: readonly RewardsItineraryLegState[]
  selectedMerchantId: string
  originCoords: { lat: number; lng: number } | null
  showOriginPin: boolean
  areaLabel: string
  hasLiveRoutes: boolean
}

const MAX_MAP_MERCHANTS = 6
const MAX_STATIC_MAP_POLYLINES = 6
const ENCODED_POLYLINE_RE = /^[?-~]{2,1800}$/

function isSafeStaticMapUrl(raw: unknown): raw is string {
  return (
    typeof raw === 'string' &&
    raw.startsWith('https://maps.googleapis.com/maps/api/staticmap?')
  )
}

function isValidWirePolyline(raw: unknown): raw is string {
  return typeof raw === 'string' && ENCODED_POLYLINE_RE.test(raw)
}

interface ResolvedRoutePolylines {
  orderedEncodedPolylines: string[]
  hasPartialMissingGeometry: boolean
}

function resolveOrderedPolylines(
  merchants: readonly RewardsMerchant[],
  mode: RewardsViewId,
  arrivalLeg: RewardsArrivalLegState | null,
  itineraryLegs: readonly RewardsItineraryLegState[],
  hasOriginPin: boolean,
  hasLiveRoutes: boolean,
): ResolvedRoutePolylines {
  if (mode !== 'itinerary' || merchants.length === 0) {
    return {
      orderedEncodedPolylines: [],
      hasPartialMissingGeometry: false,
    }
  }

  const ordered: string[] = []
  const firstStop = merchants[0]
  const hasArrivalPoly =
    hasOriginPin &&
    firstStop !== undefined &&
    arrivalLeg !== null &&
    arrivalLeg.to_id === firstStop.id &&
    isValidWirePolyline(arrivalLeg.encoded_polyline)
  if (hasArrivalPoly && arrivalLeg?.encoded_polyline) {
    ordered.push(arrivalLeg.encoded_polyline)
  }

  const legByPair = new Map<string, RewardsItineraryLegState>()
  for (const leg of itineraryLegs) {
    legByPair.set(`${leg.from_id}->${leg.to_id}`, leg)
  }

  let allAdjacentPresent = true
  for (let i = 0; i < merchants.length - 1; i++) {
    const cur = merchants[i]
    const nxt = merchants[i + 1]
    if (!cur || !nxt) continue
    const leg = legByPair.get(`${cur.id}->${nxt.id}`)
    if (leg && isValidWirePolyline(leg.encoded_polyline)) {
      ordered.push(leg.encoded_polyline)
    } else {
      allAdjacentPresent = false
    }
  }

  return {
    orderedEncodedPolylines: ordered.slice(0, MAX_STATIC_MAP_POLYLINES),
    hasPartialMissingGeometry:
      hasLiveRoutes && (!allAdjacentPresent || (hasOriginPin && !hasArrivalPoly)),
  }
}

export function RewardsMap({
  merchants,
  mode,
  travelMode,
  arrivalLeg,
  itineraryLegs,
  selectedMerchantId,
  originCoords,
  showOriginPin,
  areaLabel,
  hasLiveRoutes,
}: RewardsMapProps) {
  const [mapFetchState, setMapFetchState] = useState<{ key: string; url: string | null }>({
    key: '',
    url: null,
  })
  const [failedUrl, setFailedUrl] = useState<string | null>(null)

  const boundedMerchants = useMemo(() => merchants.slice(0, MAX_MAP_MERCHANTS), [merchants])
  const merchantIdsKey = useMemo(
    () => boundedMerchants.map((m) => m.id).join(','),
    [boundedMerchants],
  )
  const originLat = showOriginPin && originCoords ? originCoords.lat : null
  const originLng = showOriginPin && originCoords ? originCoords.lng : null
  const hasOriginPin = originLat !== null && originLng !== null

  const geometry = useMemo(
    () =>
      resolveOrderedPolylines(
        boundedMerchants,
        mode,
        arrivalLeg,
        itineraryLegs,
        hasOriginPin,
        hasLiveRoutes,
      ),
    [boundedMerchants, mode, arrivalLeg, itineraryLegs, hasOriginPin, hasLiveRoutes],
  )

  const polylinesKey = geometry.orderedEncodedPolylines.join('\n')
  const requestKey = `${merchantIdsKey}\u0000${mode}\u0000${polylinesKey}\u0000${originLat ?? ''}\u0000${originLng ?? ''}`

  useEffect(() => {
    if (!merchantIdsKey || typeof fetch !== 'function') {
      return
    }
    const ctrl = new AbortController()

    // Forward origin to our same-origin proxy only when showOriginPin is active;
    // the proxy performs canonical Python Decimal 3dp quantization before calling Static Maps.
    const body: Record<string, unknown> = {
      merchantIds: merchantIdsKey.split(','),
      mode,
      showOriginPin: hasOriginPin,
    }
    if (mode === 'itinerary' && polylinesKey) {
      body.encodedPolylines = polylinesKey.split('\n')
    }
    if (hasOriginPin) {
      body.origin = { lat: originLat, lng: originLng }
    }

    void fetch('/api/maps/static-url', {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: ctrl.signal,
    })
      .then((resp) => (resp.ok ? (resp.json() as Promise<{ url?: unknown }>) : { url: null }))
      .then((data) => {
        if (ctrl.signal.aborted) return
        setMapFetchState({
          key: requestKey,
          url: isSafeStaticMapUrl(data.url) ? data.url : null,
        })
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setMapFetchState({ key: requestKey, url: null })
        }
      })

    return () => {
      ctrl.abort()
    }
  }, [requestKey, merchantIdsKey, mode, polylinesKey, hasOriginPin, originLat, originLng])

  const activeStaticUrl = mapFetchState.key === requestKey ? mapFetchState.url : null
  const useLiveGoogleImg = activeStaticUrl !== null && failedUrl !== activeStaticUrl
  const mapAlt =
    mode === 'itinerary'
      ? `Map showing ${boundedMerchants.length} local itinerary ${boundedMerchants.length === 1 ? 'stop' : 'stops'} around ${areaLabel}`
      : `Map showing ${boundedMerchants.length} local rewards ${boundedMerchants.length === 1 ? 'venue' : 'venues'} around ${areaLabel}`
  const summaryLabel =
    mode === 'itinerary'
      ? `Summary of ${boundedMerchants.length} local itinerary ${boundedMerchants.length === 1 ? 'stop' : 'stops'} around ${areaLabel}`
      : `Summary of ${boundedMerchants.length} local rewards ${boundedMerchants.length === 1 ? 'venue' : 'venues'} around ${areaLabel}`
  // Walking itineraries always use pedestrian inter-stop routes regardless of arrival travelMode.
  const showWalkingBetaNotice =
    mode === 'itinerary' || (travelMode === 'WALK' && hasLiveRoutes)
  const showManualStopOrderCaption =
    !useLiveGoogleImg &&
    mode === 'itinerary' &&
    !hasLiveRoutes &&
    boundedMerchants.length >= 2

  if (boundedMerchants.length === 0) {
    return null
  }

  return (
    <div className="border-b border-brand-divider pb-3 pt-3" data-testid="rewards-map-section">
      <div className="border border-brand-divider rounded-lg overflow-hidden bg-[#faf9f6]">
        {useLiveGoogleImg ? (
          /* Render Google Static Map directly from maps.googleapis.com with zero overlays over watermark. */
          <img
            src={activeStaticUrl}
            alt={mapAlt}
            data-testid="rewards-google-static-map"
            onError={() => setFailedUrl(activeStaticUrl)}
            className="w-full aspect-[2/1] object-cover block"
          />
        ) : (
          /* Coordinate-free stop summary card shown when Static Maps is unconfigured or unavailable. */
          <div
            role="region"
            aria-label={summaryLabel}
            data-testid="rewards-map-summary-card"
            className="p-3.5 bg-[#faf9f6]"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-brand-divider">
              <div className="flex items-center gap-1.5 text-[0.75rem] font-semibold text-brand-text min-w-0">
                <MapPin size={14} aria-hidden="true" className="text-brand-green shrink-0" />
                <span className="truncate">{areaLabel}</span>
              </div>
              <div className="flex items-center gap-2 text-[0.6875rem] text-brand-muted">
                {hasOriginPin && (
                  <span
                    data-testid="rewards-summary-origin-badge"
                    className="font-medium text-brand-green"
                  >
                    Start area included
                  </span>
                )}
                <span className="tabular-nums">
                  {boundedMerchants.length}{' '}
                  {mode === 'itinerary'
                    ? boundedMerchants.length === 1
                      ? 'stop'
                      : 'stops'
                    : boundedMerchants.length === 1
                      ? 'venue'
                      : 'venues'}
                </span>
              </div>
            </div>

            <ol className="list-none m-0 p-0 mt-2.5 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-2">
              {boundedMerchants.map((merchant, idx) => {
                const selected = merchant.id === selectedMerchantId
                return (
                  <li
                    key={merchant.id}
                    data-summary-merchant-id={merchant.id}
                    data-selected={selected ? 'true' : undefined}
                    className={
                      'flex items-center gap-2 text-[0.75rem] leading-snug min-w-0 ' +
                      (selected ? 'font-semibold text-brand-green' : 'text-brand-text')
                    }
                  >
                    <span
                      aria-hidden="true"
                      className={
                        'w-5 h-5 rounded-full text-white text-[0.6875rem] font-bold inline-flex items-center justify-center shrink-0 ' +
                        (selected ? 'bg-[#073825]' : 'bg-brand-green')
                      }
                    >
                      {idx + 1}
                    </span>
                    <span className="truncate">{merchant.name}</span>
                    <span className="text-brand-muted truncate shrink-0">
                      · {merchant.neighbourhood}
                    </span>
                  </li>
                )
              })}
            </ol>
          </div>
        )}
      </div>

      {/* Captions and beta cautions strictly below the map frame (never covering Google attribution). */}
      <div className="mt-2 space-y-1.5 text-[0.75rem] text-brand-muted leading-snug">
        {geometry.hasPartialMissingGeometry && (
          <p
            role="status"
            data-testid="rewards-incomplete-route-caption"
            className="text-brand-text"
          >
            Part of the street walking path could not be loaded. Open the route links below for
            directions.
          </p>
        )}
        {showManualStopOrderCaption && (
          <p data-testid="rewards-illustrative-caption">
            Suggested stop order. Ask the concierge for a live street-level walking route or open
            Google Maps for directions.
          </p>
        )}
        {!useLiveGoogleImg && !showManualStopOrderCaption && !geometry.hasPartialMissingGeometry && (
          <p>
            {mode === 'itinerary' && hasLiveRoutes
              ? `Live walking stop summary for ${areaLabel}. Open directions below for turn-by-turn routes.`
              : `Local rewards summary for ${areaLabel}.`}
          </p>
        )}
        {showWalkingBetaNotice && (
          <p data-testid="rewards-walking-beta-notice">
            Walking routes are in beta. Check pedestrian paths and crossings.
          </p>
        )}
      </div>
    </div>
  )
}
