import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { RewardsMap } from '../pages/rewards/RewardsMap'
import type { RewardsMerchant } from '../data/rewardsCatalog'

const origFetch = globalThis.fetch

function makeMerchant(index: number): RewardsMerchant {
  return {
    id: `synth-venue-${index}`,
    name: `Synthetic Venue ${index}`,
    city: 'bath',
    neighbourhood: 'City Centre',
    address: `${index} High Street, Bath`,
    postcode: 'BA1 1AA',
    lat: 51.381 + index * 0.001,
    lng: -2.359 - index * 0.001,
    category: index % 2 === 0 ? 'shops' : 'coffee_and_bakery',
    offer_title: 'local goods',
    reward_type: 'percentage_off',
    discount_pct: 10,
    typical_spend_pence: 1500,
    fallback_hours_by_day: {
      weekday: '09:00-17:30',
      saturday: '09:30-17:30',
      sunday: '10:00-16:00',
    },
    indoor: true,
    short_blurb: 'Independent venue.',
    itinerary_slot: 'morning',
  }
}

const SYNTHETIC_PAIR: RewardsMerchant[] = [makeMerchant(1), makeMerchant(2)]
const SYNTHETIC_TRIPLE: RewardsMerchant[] = [makeMerchant(1), makeMerchant(2), makeMerchant(3)]

const ARRIVAL_POLY = '_p~iF~ps|U_ulLnnqC_mqNvxq`@'
const LEG1_POLY = '_p~iF~ps|U_ulLnnqC'
const LEG2_POLY = '_p~iF~ps|U_mqNvxq`@'

afterEach(() => {
  cleanup()
  globalThis.fetch = origFetch
})

describe('RewardsMap', () => {
  it('omits origin when showOriginPin is false, quantizes exact half-up 3dp (including negative ties) when true, and falls back to SVG on error', async () => {
    const staticUrl =
      'https://maps.googleapis.com/maps/api/staticmap?size=640x320&scale=2&key=TEST_KEY'
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ url: staticUrl }),
    })
    globalThis.fetch = fetchMock as unknown as typeof fetch

    const { rerender } = render(
      <RewardsMap
        merchants={SYNTHETIC_PAIR}
        mode="nearby"
        travelMode="WALK"
        arrivalLeg={null}
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={{ lat: 51.3825, lng: -2.3605 }}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
      />,
    )

    const img = await screen.findByTestId('rewards-google-static-map')
    expect(img).toHaveAttribute('src', staticUrl)
    const bodyWithoutPin = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(bodyWithoutPin.showOriginPin).toBe(false)
    expect(bodyWithoutPin).not.toHaveProperty('origin')

    // Enabling showOriginPin sends exact Decimal half-up 3dp coords (51.3825 -> 51.383, -2.3605 -> -2.361)
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_PAIR}
        mode="nearby"
        travelMode="WALK"
        arrivalLeg={null}
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={{ lat: 51.3825, lng: -2.3605 }}
        showOriginPin={true}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    const bodyWithPin = JSON.parse(String((fetchMock.mock.calls[1]![1] as RequestInit).body))
    expect(bodyWithPin.showOriginPin).toBe(true)
    expect(bodyWithPin.origin).toEqual({ lat: 51.383, lng: -2.361 })

    // On <img> error, falls back cleanly to non-interactive accessible editorial SVG schematic
    // plotting the exact same 3dp quantized origin (zero raw GPS precision leak in SVG coords!)
    // Because SYNTHETIC_PAIR spans (51.382, -2.360)..(51.383, -2.361) in Bath, an unquantized
    // midpoint (51.3825, -2.3605) would land at the SVG centre (320, 160), whereas the 3dp
    // quantized origin (51.383, -2.361) lands exactly on Stop 2's pin (~68 px away!).
    const liveImg = await screen.findByTestId('rewards-google-static-map')
    fireEvent.error(liveImg)
    const svg = await screen.findByTestId('rewards-svg-fallback-map')
    expect(svg).toBeInTheDocument()
    expect(svg.querySelectorAll('[onclick]')).toHaveLength(0)
    const rawOriginCircle = svg.querySelector('[data-testid="rewards-svg-origin-pin"] circle')!
    const rawOriginCx = rawOriginCircle.getAttribute('cx')
    const rawOriginCy = rawOriginCircle.getAttribute('cy')
    const stop2Circle = svg.querySelector('[data-pin-merchant-id="synth-venue-2"] circle')!
    expect(rawOriginCx).toBe(stop2Circle.getAttribute('cx'))
    expect(rawOriginCy).toBe(stop2Circle.getAttribute('cy'))
    expect(rawOriginCx).not.toBe('320')
    expect(rawOriginCy).not.toBe('160')

    // Re-render with pre-quantized 3dp coords (51.383, -2.361) -> identical SVG pin coordinates
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_PAIR}
        mode="nearby"
        travelMode="WALK"
        arrivalLeg={null}
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={{ lat: 51.383, lng: -2.361 }}
        showOriginPin={true}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
      />,
    )
    const quantizedCircle = screen
      .getByTestId('rewards-svg-fallback-map')
      .querySelector('[data-testid="rewards-svg-origin-pin"] circle')!
    expect(quantizedCircle.getAttribute('cx')).toBe(rawOriginCx)
    expect(quantizedCircle.getAttribute('cy')).toBe(rawOriginCy)
  })

  it('orders [arrivalPoly, ...adjacentLegPolys] for POST /api/maps/static-url and SVG fallback, withholds arrival when pin is off, and surfaces incomplete-route retry without fabricating chords', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ url: null }),
    })
    globalThis.fetch = fetchMock as unknown as typeof fetch
    const retrySpy = vi.fn()

    const { rerender } = render(
      <RewardsMap
        merchants={SYNTHETIC_TRIPLE}
        mode="itinerary"
        travelMode="DRIVE"
        arrivalLeg={{
          to_id: SYNTHETIC_TRIPLE[0]!.id,
          distance_meters: 220,
          duration_minutes: 3,
          distance_status: 'live',
          encoded_polyline: ARRIVAL_POLY,
        }}
        itineraryLegs={[
          // Deliberately pass legs out of order to prove exact stop-order assembly!
          {
            from_id: SYNTHETIC_TRIPLE[1]!.id,
            to_id: SYNTHETIC_TRIPLE[2]!.id,
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG2_POLY,
          },
          {
            from_id: SYNTHETIC_TRIPLE[0]!.id,
            to_id: SYNTHETIC_TRIPLE[1]!.id,
            distance_meters: 310,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG1_POLY,
          },
        ]}
        selectedMerchantId=""
        originCoords={{ lat: 51.38, lng: -2.358 }}
        showOriginPin={true}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
        onRetryWalkingRoute={retrySpy}
      />,
    )

    await waitFor(() => {
      expect(screen.getByTestId('rewards-svg-fallback-map')).toBeInTheDocument()
    })
    const sentOrdered = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(sentOrdered.showOriginPin).toBe(true)
    expect(sentOrdered.origin).toEqual({ lat: 51.38, lng: -2.358 })
    expect(sentOrdered.encodedPolylines).toEqual([ARRIVAL_POLY, LEG1_POLY, LEG2_POLY])

    const svgPolys = screen.getAllByTestId('rewards-svg-polyline')
    expect(svgPolys).toHaveLength(3)
    expect(svgPolys.map((el) => el.getAttribute('data-segment-role'))).toEqual([
      'arrival',
      'leg',
      'leg',
    ])
    expect(screen.queryByTestId('rewards-incomplete-route-caption')).toBeNull()
    expect(screen.getByTestId('rewards-walking-beta-notice')).toBeInTheDocument()

    // With showOriginPin=false (browser pin off), arrival polyline and origin are both withheld,
    // while complete inter-stop legs stay rendered cleanly without a false incomplete warning!
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_TRIPLE}
        mode="itinerary"
        travelMode="WALK"
        arrivalLeg={{
          to_id: SYNTHETIC_TRIPLE[0]!.id,
          distance_meters: 220,
          duration_minutes: 3,
          distance_status: 'live',
          encoded_polyline: ARRIVAL_POLY,
        }}
        itineraryLegs={[
          {
            from_id: SYNTHETIC_TRIPLE[0]!.id,
            to_id: SYNTHETIC_TRIPLE[1]!.id,
            distance_meters: 310,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG1_POLY,
          },
          {
            from_id: SYNTHETIC_TRIPLE[1]!.id,
            to_id: SYNTHETIC_TRIPLE[2]!.id,
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG2_POLY,
          },
        ]}
        selectedMerchantId=""
        originCoords={{ lat: 51.38, lng: -2.358 }}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
        onRetryWalkingRoute={retrySpy}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    const sentNoOrigin = JSON.parse(String((fetchMock.mock.calls[1]![1] as RequestInit).body))
    expect(sentNoOrigin.showOriginPin).toBe(false)
    expect(sentNoOrigin).not.toHaveProperty('origin')
    expect(sentNoOrigin.encodedPolylines).toEqual([LEG1_POLY, LEG2_POLY])
    expect(screen.queryByTestId('rewards-incomplete-route-caption')).toBeNull()

    // Partial missing geometry on a live itinerary renders honest incomplete-route caption + retry button,
    // and NEVER draws a fake dashed chord!
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_TRIPLE}
        mode="itinerary"
        travelMode="WALK"
        arrivalLeg={{
          to_id: SYNTHETIC_TRIPLE[0]!.id,
          distance_meters: 220,
          duration_minutes: 3,
          distance_status: 'live',
        }}
        itineraryLegs={[
          {
            from_id: SYNTHETIC_TRIPLE[0]!.id,
            to_id: SYNTHETIC_TRIPLE[1]!.id,
            distance_meters: 310,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: LEG1_POLY,
          },
          {
            from_id: SYNTHETIC_TRIPLE[1]!.id,
            to_id: SYNTHETIC_TRIPLE[2]!.id,
            distance_meters: 290,
            duration_minutes: 4,
            distance_status: 'approximate',
          },
        ]}
        selectedMerchantId=""
        originCoords={{ lat: 51.38, lng: -2.358 }}
        showOriginPin={true}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
        onRetryWalkingRoute={retrySpy}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    expect(screen.getByTestId('rewards-incomplete-route-caption')).toHaveTextContent(
      /Part of the street walking path could not be loaded/i,
    )
    expect(screen.queryByTestId('rewards-svg-illustrative-line')).toBeNull()
    fireEvent.click(screen.getByTestId('retry-walking-route-btn'))
    expect(retrySpy).toHaveBeenCalledTimes(1)

    // Manual itinerary (hasLiveRoutes=false) shows dashed stop-order preview & caption
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_PAIR}
        mode="itinerary"
        travelMode="WALK"
        arrivalLeg={null}
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={null}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={false}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4))
    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.getByTestId('rewards-illustrative-caption')).toHaveTextContent(
      /Suggested stop order/i,
    )
    expect(screen.getByTestId('rewards-svg-illustrative-line')).toBeInTheDocument()
  })

  it('caps merchantIds and SVG pins at 6 even when given 7 venues', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ url: null }),
    })
    globalThis.fetch = fetchMock as unknown as typeof fetch
    const sevenMerchants = [1, 2, 3, 4, 5, 6, 7].map(makeMerchant)

    render(
      <RewardsMap
        merchants={sevenMerchants}
        mode="nearby"
        travelMode="WALK"
        arrivalLeg={null}
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={null}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={false}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    const sentBody = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(sentBody.merchantIds).toHaveLength(6)
    expect(
      screen.getByTestId('rewards-svg-fallback-map').querySelectorAll('[data-pin-merchant-id]'),
    ).toHaveLength(6)
  })
})
