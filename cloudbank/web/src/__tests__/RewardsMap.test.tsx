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
    category: index % 2 === 0 ? 'shops' : 'food_and_drink',
    offer_title: 'local goods',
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

afterEach(() => {
  cleanup()
  globalThis.fetch = origFetch
})

describe('RewardsMap', () => {
  it('omits origin from POST /api/maps/static-url when showOriginPin is false, includes rounded 3dp origin when true, and falls back to non-interactive SVG on error (F4, F11)', async () => {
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
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={{ lat: 53.482499, lng: -2.235688 }}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
      />,
    )

    const img = await screen.findByTestId('rewards-google-static-map')
    expect(img).toHaveAttribute('src', staticUrl)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/maps/static-url',
      expect.objectContaining({
        method: 'POST',
        cache: 'no-store',
        credentials: 'same-origin',
      }),
    )
    const bodyWithoutPin = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(bodyWithoutPin.showOriginPin).toBe(false)
    expect(bodyWithoutPin).not.toHaveProperty('origin')

    // Enabling showOriginPin explicitly sends 3-decimal origin
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_PAIR}
        mode="nearby"
        travelMode="WALK"
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={{ lat: 53.482499, lng: -2.235688 }}
        showOriginPin={true}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    const bodyWithPin = JSON.parse(String((fetchMock.mock.calls[1]![1] as RequestInit).body))
    expect(bodyWithPin.showOriginPin).toBe(true)
    expect(bodyWithPin.origin).toEqual({ lat: 53.482, lng: -2.236 })

    // On <img> error, falls back cleanly to non-interactive accessible editorial SVG schematic
    const liveImg = await screen.findByTestId('rewards-google-static-map')
    fireEvent.error(liveImg)
    const svg = await screen.findByTestId('rewards-svg-fallback-map')
    expect(svg).toBeInTheDocument()
    expect(svg.querySelectorAll('[onclick]')).toHaveLength(0)
  })

  it('decodes non-straight walking polylines, keeps walking beta notice on DRIVE-arrival itineraries (F7), and caps requests and pins at 6 (F9)', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ url: null }),
    })
    globalThis.fetch = fetchMock as unknown as typeof fetch

    const sevenMerchants = [1, 2, 3, 4, 5, 6, 7].map(makeMerchant)

    const { rerender } = render(
      <RewardsMap
        merchants={sevenMerchants}
        mode="itinerary"
        travelMode="DRIVE"
        itineraryLegs={[
          {
            from_id: sevenMerchants[0]!.id,
            to_id: sevenMerchants[1]!.id,
            distance_meters: 310,
            duration_minutes: 4,
            distance_status: 'live',
            encoded_polyline: '_p~iF~ps|U_ulLnnqC_mqNvxq`@',
          },
        ]}
        selectedMerchantId=""
        originCoords={null}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={true}
      />,
    )

    await waitFor(() => {
      expect(screen.getByTestId('rewards-svg-fallback-map')).toBeInTheDocument()
    })
    // F9: POST caps merchantIds at 6 and SVG renders 6 pins
    const sentBody = JSON.parse(String((fetchMock.mock.calls[0]![1] as RequestInit).body))
    expect(sentBody.merchantIds).toHaveLength(6)
    expect(
      screen.getByTestId('rewards-svg-fallback-map').querySelectorAll('[data-pin-merchant-id]'),
    ).toHaveLength(6)

    // F7: Walking beta caution stays visible on walking itineraries even when arrival travelMode is DRIVE
    expect(screen.getByTestId('rewards-walking-beta-notice')).toHaveTextContent(
      /Walking routes are in beta/i,
    )

    const polyline = screen.getByTestId('rewards-svg-polyline')
    expect((polyline.getAttribute('points') ?? '').trim().split(/\s+/)).toHaveLength(3)
    expect(screen.queryByTestId('rewards-illustrative-caption')).toBeNull()

    // Without encoded_polyline, shows illustrative dashed stop-order caption
    rerender(
      <RewardsMap
        merchants={SYNTHETIC_PAIR}
        mode="itinerary"
        travelMode="WALK"
        itineraryLegs={[]}
        selectedMerchantId=""
        originCoords={null}
        showOriginPin={false}
        areaLabel="Bath Centre"
        hasLiveRoutes={false}
      />,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.getByTestId('rewards-illustrative-caption')).toHaveTextContent(
      /Illustrative stop order/i,
    )
    expect(screen.getByTestId('rewards-svg-illustrative-line')).toBeInTheDocument()
  })
})
