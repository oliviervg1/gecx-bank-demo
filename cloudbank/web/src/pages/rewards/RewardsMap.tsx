import { useEffect, useMemo, useState } from 'react'
import type {
  RewardsItineraryLegState,
  RewardsTravelMode,
  RewardsViewId,
} from '../../agent/protocol'
import { decodeGooglePolyline, type DecodedPoint, type RewardsMerchant } from '../../data/rewardsCatalog'

interface RewardsMapProps {
  merchants: readonly RewardsMerchant[]
  mode: RewardsViewId
  travelMode: RewardsTravelMode
  itineraryLegs: readonly RewardsItineraryLegState[]
  selectedMerchantId: string
  originCoords: { lat: number; lng: number } | null
  showOriginPin: boolean
  areaLabel: string
  hasLiveRoutes: boolean
}

const MAX_MAP_MERCHANTS = 6
const SVG_WIDTH = 640
const SVG_HEIGHT = 320
const SVG_PAD_X = 52
const SVG_PAD_Y = 44

function isSafeStaticMapUrl(raw: unknown): raw is string {
  return (
    typeof raw === 'string' &&
    raw.startsWith('https://maps.googleapis.com/maps/api/staticmap?')
  )
}

interface ProjectedSchematic {
  pins: Array<{ id: string; name: string; index: number; x: number; y: number }>
  origin: { x: number; y: number } | null
  decodedSegments: Array<Array<{ x: number; y: number }>>
  illustrativeConnector: Array<{ x: number; y: number }>
}

function projectSchematic(
  merchants: readonly RewardsMerchant[],
  mode: RewardsViewId,
  itineraryLegs: readonly RewardsItineraryLegState[],
  originCoords: { lat: number; lng: number } | null,
  showOriginPin: boolean,
): ProjectedSchematic {
  const decodedRaw: DecodedPoint[][] =
    mode === 'itinerary'
      ? itineraryLegs
          .map((leg) => (leg.encoded_polyline ? decodeGooglePolyline(leg.encoded_polyline) : []))
          .filter((pts) => pts.length >= 2)
      : []

  const allPoints: DecodedPoint[] = []
  for (const m of merchants) {
    allPoints.push({ lat: m.lat, lng: m.lng })
  }
  if (showOriginPin && originCoords) {
    allPoints.push(originCoords)
  }
  for (const seg of decodedRaw) {
    for (const pt of seg) {
      allPoints.push(pt)
    }
  }

  if (allPoints.length === 0) {
    return { pins: [], origin: null, decodedSegments: [], illustrativeConnector: [] }
  }

  let minLat = Infinity
  let maxLat = -Infinity
  let minLng = Infinity
  let maxLng = -Infinity
  for (const pt of allPoints) {
    if (pt.lat < minLat) minLat = pt.lat
    if (pt.lat > maxLat) maxLat = pt.lat
    if (pt.lng < minLng) minLng = pt.lng
    if (pt.lng > maxLng) maxLng = pt.lng
  }

  const midLat = (minLat + maxLat) / 2
  const cosLat = Math.max(0.2, Math.cos((midLat * Math.PI) / 180))
  const spanLng = Math.max((maxLng - minLng) * cosLat, 0.0025)
  const spanLat = Math.max(maxLat - minLat, 0.002)

  const usableW = SVG_WIDTH - SVG_PAD_X * 2
  const usableH = SVG_HEIGHT - SVG_PAD_Y * 2
  const scale = Math.min(usableW / spanLng, usableH / spanLat)
  const centerX = SVG_WIDTH / 2
  const centerY = SVG_HEIGHT / 2
  const midLng = (minLng + maxLng) / 2

  const project = (pt: DecodedPoint): { x: number; y: number } => ({
    x: Math.round((centerX + (pt.lng - midLng) * cosLat * scale) * 10) / 10,
    y: Math.round((centerY - (pt.lat - midLat) * scale) * 10) / 10,
  })

  const pins = merchants.map((m, idx) => {
    const pos = project({ lat: m.lat, lng: m.lng })
    return { id: m.id, name: m.name, index: idx + 1, x: pos.x, y: pos.y }
  })

  const origin = showOriginPin && originCoords ? project(originCoords) : null
  const decodedSegments = decodedRaw.map((seg) => seg.map(project))
  const illustrativeConnector =
    mode === 'itinerary' && decodedSegments.length === 0 && pins.length >= 2
      ? pins.map((p) => ({ x: p.x, y: p.y }))
      : []

  return { pins, origin, decodedSegments, illustrativeConnector }
}

export function RewardsMap({
  merchants,
  mode,
  travelMode,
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
  const polylinesKey = useMemo(
    () =>
      mode === 'itinerary'
        ? itineraryLegs
            .map((leg) => leg.encoded_polyline)
            .filter((p): p is string => typeof p === 'string' && p.length >= 2)
            .join('\n')
        : '',
    [mode, itineraryLegs],
  )
  const originLat = showOriginPin && originCoords ? Math.round(originCoords.lat * 1000) / 1000 : null
  const originLng = showOriginPin && originCoords ? Math.round(originCoords.lng * 1000) / 1000 : null
  const requestKey = `${merchantIdsKey}\u0000${mode}\u0000${polylinesKey}\u0000${originLat ?? ''}\u0000${originLng ?? ''}`

  useEffect(() => {
    if (!merchantIdsKey || typeof fetch !== 'function') {
      return
    }
    const ctrl = new AbortController()

    const body: Record<string, unknown> = {
      merchantIds: merchantIdsKey.split(','),
      mode,
      showOriginPin: originLat !== null && originLng !== null,
    }
    if (mode === 'itinerary' && polylinesKey) {
      body.encodedPolylines = polylinesKey.split('\n')
    }
    if (originLat !== null && originLng !== null) {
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
  }, [requestKey, merchantIdsKey, mode, polylinesKey, originLat, originLng])

  const schematic = useMemo(
    () => projectSchematic(boundedMerchants, mode, itineraryLegs, originCoords, showOriginPin),
    [boundedMerchants, mode, itineraryLegs, originCoords, showOriginPin],
  )

  const activeStaticUrl = mapFetchState.key === requestKey ? mapFetchState.url : null
  const useLiveGoogleImg = activeStaticUrl !== null && failedUrl !== activeStaticUrl
  const mapAlt =
    mode === 'itinerary'
      ? `Map showing ${boundedMerchants.length} local itinerary ${boundedMerchants.length === 1 ? 'stop' : 'stops'} around ${areaLabel}`
      : `Map showing ${boundedMerchants.length} local rewards ${boundedMerchants.length === 1 ? 'venue' : 'venues'} around ${areaLabel}`
  // Walking itineraries always use pedestrian inter-stop routes regardless of arrival travelMode.
  const showWalkingBetaNotice =
    mode === 'itinerary' || (travelMode === 'WALK' && hasLiveRoutes)
  const showIllustrativeStopOrderCaption =
    !useLiveGoogleImg &&
    mode === 'itinerary' &&
    boundedMerchants.length >= 2 &&
    schematic.decodedSegments.length === 0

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
          <svg
            role="img"
            aria-label={mapAlt}
            data-testid="rewards-svg-fallback-map"
            viewBox={`0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`}
            className="w-full aspect-[2/1] block bg-[#faf9f6]"
          >
            {/* Subtle editorial gridlines */}
            <g stroke="#e5e3dc" strokeWidth="1">
              <line x1="0" y1="80" x2={SVG_WIDTH} y2="80" />
              <line x1="0" y1="160" x2={SVG_WIDTH} y2="160" />
              <line x1="0" y1="240" x2={SVG_WIDTH} y2="240" />
              <line x1="160" y1="0" x2="160" y2={SVG_HEIGHT} />
              <line x1="320" y1="0" x2="320" y2={SVG_HEIGHT} />
              <line x1="480" y1="0" x2="480" y2={SVG_HEIGHT} />
            </g>

            {/* Real decoded street-level walking polylines when available */}
            {schematic.decodedSegments.map((seg, idx) => (
              <polyline
                key={`poly-${idx}`}
                data-testid="rewards-svg-polyline"
                points={seg.map((pt) => `${pt.x},${pt.y}`).join(' ')}
                fill="none"
                stroke="#0a4d35"
                strokeWidth="3.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ))}

            {/* Faint dashed connector only for illustrative manual stop order */}
            {schematic.illustrativeConnector.length >= 2 && (
              <polyline
                data-testid="rewards-svg-illustrative-line"
                points={schematic.illustrativeConnector.map((pt) => `${pt.x},${pt.y}`).join(' ')}
                fill="none"
                stroke="#8f8c84"
                strokeWidth="2"
                strokeDasharray="6 5"
              />
            )}

            {/* Optional browser origin marker */}
            {schematic.origin && (
              <g data-testid="rewards-svg-origin-pin">
                <circle
                  cx={schematic.origin.x}
                  cy={schematic.origin.y}
                  r="7"
                  fill="#141413"
                  stroke="#ffffff"
                  strokeWidth="2"
                />
              </g>
            )}

            {/* Numbered merchant markers (decorative pins synced with accessible list selection below) */}
            {schematic.pins.map((pin) => {
              const selected = pin.id === selectedMerchantId
              return (
                <g key={pin.id} data-pin-merchant-id={pin.id}>
                  <circle
                    cx={pin.x}
                    cy={pin.y}
                    r={selected ? 16 : 13}
                    fill={selected ? '#073825' : '#0a4d35'}
                    stroke="#ffffff"
                    strokeWidth="2.5"
                  />
                  <text
                    x={pin.x}
                    y={pin.y + 4.5}
                    textAnchor="middle"
                    fill="#ffffff"
                    fontSize="12"
                    fontWeight="700"
                    fontFamily="Inter Variable, system-ui, sans-serif"
                  >
                    {pin.index}
                  </text>
                </g>
              )
            })}
          </svg>
        )}
      </div>

      {/* Captions and beta cautions strictly below the map frame (never covering Google attribution). */}
      <div className="mt-2 space-y-1 text-[0.75rem] text-brand-muted leading-snug">
        {showIllustrativeStopOrderCaption && (
          <p data-testid="rewards-illustrative-caption">
            Illustrative stop order. Open Google Maps for walking directions.
          </p>
        )}
        {!useLiveGoogleImg && !showIllustrativeStopOrderCaption && (
          <p>
            {schematic.decodedSegments.length > 0
              ? `Neighbourhood walking schematic for ${areaLabel}.`
              : `Neighbourhood overview for ${areaLabel}.`}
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
