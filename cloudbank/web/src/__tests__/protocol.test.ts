import { describe, it, expect } from 'vitest'
import Ajv from 'ajv'
import uiViewStateSchema from '../../../shared/ui_view_state.schema.json'
import wsProtocolSchema from '../../../shared/ws_protocol.schema.json'
import {
  MAX_AUDIO_B64_LEN,
  MAX_CLIENT_TEXT_CHARS,
  isAllowedMapsAttributionUrl,
  isAllowedMapsLinkUrl,
  parseServerMsg,
  parseUiViewStatePayload,
  serializeClientMsg,
  type ClientMsg,
  type ServerMsg,
} from '../agent/protocol'
import { buildClientStart } from '../agent/sessionVariables'

function createProtocolValidators() {
  const ajv = new Ajv({ allErrors: true, strict: false })

  ajv.addSchema(uiViewStateSchema)
  ajv.addSchema(wsProtocolSchema)

  const wsId = wsProtocolSchema.$id
  const validateRoot = ajv.getSchema(wsId)
  const validateClient = ajv.getSchema(`${wsId}#/definitions/ClientMsg`)
  const validateServer = ajv.getSchema(`${wsId}#/definitions/ServerMsg`)

  if (!validateRoot || !validateClient || !validateServer) {
    throw new Error('Failed to compile ws_protocol.schema.json validators with Ajv')
  }

  return { ajv, validateRoot, validateClient, validateServer }
}

const { ajv, validateRoot, validateClient, validateServer } = createProtocolValidators()

describe('protocol.ts: validated with Ajv against shared/ws_protocol.schema.json', () => {
  it('serializes all ClientMsg variants in strict conformance with ws_protocol.schema.json', () => {
    const clientSamples: ClientMsg[] = [
      buildClientStart('chloe', { demoDate: '2026-11-24', timeOfDay: 'morning' }),
      buildClientStart('sarah', {
        demoDate: '2026-11-24',
        timeOfDay: 'evening',
        sessionId: 'sess-resume-1',
        lastUiSeq: 4,
      }),
      { type: 'audio', data: 'AAAA' },
      { type: 'text', text: 'Show my savings pot' },
      { type: 'location', lat: 53.4824, lng: -2.2356 },
      { type: 'location', lat: 53.4824, lng: -2.2356, resetOverride: true, grantId: 3 },
      { type: 'location', lat: null, lng: null },
      { type: 'stop' },
    ]

    for (const sample of clientSamples) {
      const wireObj: unknown = JSON.parse(serializeClientMsg(sample))
      expect(validateClient(wireObj), ajv.errorsText(validateClient.errors)).toBe(true)
      expect(validateRoot(wireObj), ajv.errorsText(validateRoot.errors)).toBe(true)
    }
  })

  it('parses all 13 ServerMsg variants in strict conformance with ws_protocol.schema.json', () => {
    const serverPayloads: Array<Record<string, unknown>> = [
      { type: 'ready', sessionId: 'sess-123' },
      { type: 'audio', data: 'AAAA' },
      { type: 'transcript', text: 'hi', isFinal: true },
      { type: 'text', text: 'Hello', partial: true },
      {
        type: 'ui_state',
        tier: 2,
        state: {
          seq: 1,
          page: 'spending',
          view: 'subscriptions',
          period: 'this_month',
          highlight_vendor: 'Netflix',
          anomaly_status: 'confirmed',
        },
      },
      {
        type: 'turn_diagnostics',
        turnIndex: 1,
        agentTransfers: [{ targetAgent: 'savings_agent' }],
      },
      {
        type: 'search_suggestions',
        htmls: ['<div>q</div>'],
        webSearchQueries: ['cancel netflix'],
        citations: [{ title: 'Netflix Help', uri: 'https://help.netflix.com/cancel' }],
      },
      { type: 'turn_complete', turnIndex: 2 },
      { type: 'go_away', sessionId: 's1' },
      { type: 'session_expired', message: 'idle' },
      { type: 'interrupt' },
      { type: 'end' },
      { type: 'error', message: 'bad field', field: 'demoDate' },
    ]

    for (const rawObj of serverPayloads) {
      expect(validateServer(rawObj), ajv.errorsText(validateServer.errors)).toBe(true)
      const parsed: ServerMsg = parseServerMsg(JSON.stringify(rawObj))
      expect(validateServer(parsed), ajv.errorsText(validateServer.errors)).toBe(true)
    }
  })

  it('parses per-vendor anomaly_by_vendor maps and enforces MAX_AUDIO_B64_LEN = 87,384 & MAX_CLIENT_TEXT_CHARS = 8,192', () => {
    expect(MAX_AUDIO_B64_LEN).toBe(87_384)
    expect(MAX_CLIENT_TEXT_CHARS).toBe(8_192)

    const parsed = parseUiViewStatePayload({
      seq: 3,
      page: 'spending',
      view: 'overview',
      highlight_vendor: 'Netflix',
      anomaly_by_vendor: {
        Netflix: 'unrecognised',
        PureGym: 'confirmed',
      },
    })
    expect(parsed.anomaly_by_vendor).toEqual({
      Netflix: 'unrecognised',
      PureGym: 'confirmed',
    })

    expect(wsProtocolSchema.definitions.ClientAudio.properties.data.maxLength).toBe(87_384)
    expect(wsProtocolSchema.definitions.ui_view_state).toEqual({
      $ref: 'ui_view_state.schema.json',
    })

    const uiFrame = { type: 'ui_state', tier: 1, state: parsed }
    expect(validateServer(uiFrame), ajv.errorsText(validateServer.errors)).toBe(true)
    expect(
      validateServer({
        type: 'ui_state',
        tier: 1,
        state: { seq: 4, page: 'spending', anomaly_by_vendor: { '<script>': 'confirmed' } },
      }),
    ).toBe(false)

    expect(() =>
      parseUiViewStatePayload({
        seq: 4,
        page: 'spending',
        anomaly_by_vendor: { '<script>': 'confirmed' },
      }),
    ).toThrow(/anomaly_by_vendor/)

    expect(() =>
      parseUiViewStatePayload({
        seq: 4,
        page: 'spending',
        anomaly_by_vendor: { Netflix: 'bogus' },
      }),
    ).toThrow(/anomaly_by_vendor/)

    expect(() => serializeClientMsg({ type: 'audio', data: '' })).toThrow(/audio frame/)
    expect(() =>
      serializeClientMsg({ type: 'audio', data: 'A'.repeat(MAX_AUDIO_B64_LEN + 1) }),
    ).toThrow(/87384/)
    expect(
      JSON.parse(serializeClientMsg({ type: 'audio', data: 'A'.repeat(MAX_AUDIO_B64_LEN) })).type,
    ).toBe('audio')

    expect(() =>
      serializeClientMsg({ type: 'text', text: 'x'.repeat(MAX_CLIENT_TEXT_CHARS + 1) }),
    ).toThrow(/8192/)
  })

  it('rejects removed client_function, malformed frames, and hostile ui_state properties', () => {
    expect(() =>
      parseServerMsg(JSON.stringify({ type: 'client_function', id: '1', name: 'x', args: {} })),
    ).toThrow(/unknown server message/i)
    expect(() => parseServerMsg(JSON.stringify({ type: 'ready' }))).toThrow(/ready frame/)
    expect(() => parseServerMsg(JSON.stringify({ type: 'audio' }))).toThrow(/audio frame/)
    expect(() =>
      parseServerMsg(
        JSON.stringify({ type: 'ui_state', tier: 1, state: { seq: 1, page: 'bogus' } }),
      ),
    ).toThrow(/ui_state frame/)
    expect(() =>
      parseServerMsg(
        JSON.stringify({
          type: 'ui_state',
          tier: 1,
          state: { seq: 1, page: 'spending', vendor: '<script>x</script>' },
        }),
      ),
    ).toThrow(/ui_state frame/)
    expect(() =>
      parseServerMsg(
        JSON.stringify({
          type: 'ui_state',
          tier: 1,
          state: { seq: 1, page: 'home', injected: true },
        }),
      ),
    ).toThrow(/unexpected property/)
    expect(() => parseServerMsg(JSON.stringify({ type: 'go_away' }))).toThrow(/go_away frame/)
  })

  it('omits null/undefined sessionId and variables on start serialization, and includes sessionId + lastUiSeq on resume', () => {
    const fresh = JSON.parse(
      serializeClientMsg(
        buildClientStart('chloe', {
          demoDate: '2026-11-24',
          timeOfDay: 'morning',
          sessionId: null,
        }),
      ),
    )
    expect(fresh).toEqual({
      type: 'start',
      persona: 'chloe',
      timeOfDay: 'morning',
      demoDate: '2026-11-24',
      clientVersion: 2,
    })
    expect(fresh).not.toHaveProperty('variables')
    expect(fresh).not.toHaveProperty('sessionId')
    expect(fresh).not.toHaveProperty('lastUiSeq')

    const resumed = JSON.parse(
      serializeClientMsg(
        buildClientStart('chloe', {
          demoDate: '2026-11-24',
          timeOfDay: 'morning',
          sessionId: 'sess-goaway',
          lastUiSeq: 5,
        }),
      ),
    )
    expect(resumed.sessionId).toBe('sess-goaway')
    expect(resumed.lastUiSeq).toBe(5)
    expect(resumed.clientVersion).toBe(2)
  })

  it('parses full rewards ui_view_state payloads, validates Maps URL allowlists, and rejects malformed ClientLocation frames', () => {
    const rewardsState = parseUiViewStatePayload({
      seq: 5,
      page: 'rewards',
      rewards_view: 'itinerary',
      rewards_category: 'all',
      rewards_city: 'Manchester',
      rewards_area_label: 'Northern Quarter, Manchester',
      rewards_location_source: 'browser',
      rewards_location_grant_id: 2,
      rewards_travel_mode: 'WALK',
      rewards_sample_offers: true,
      rewards_merchant_ids: ['manchester-chapter-one-books', 'manchester-frog-flowers'],
      rewards_selected_merchant_id: 'manchester-chapter-one-books',
      rewards_items: {
        'manchester-chapter-one-books': {
          distance_meters: 190,
          duration_minutes: 3,
          distance_status: 'live',
          hours_text: 'Open Saturday 09:00-19:00',
          hours_status: 'verified',
          maps_uri: 'https://maps.google.com/?cid=1234567890',
          itinerary_role: 'dinner',
        },
      },
      rewards_arrival_leg: {
        to_id: 'manchester-chapter-one-books',
        distance_meters: 190,
        duration_minutes: 3,
        distance_status: 'live',
        encoded_polyline: '_p~iF~ps|U_ulLnnqC',
      },
      rewards_itinerary_legs: [
        {
          from_id: 'manchester-chapter-one-books',
          to_id: 'manchester-frog-flowers',
          distance_meters: 290,
          duration_minutes: 4,
          distance_status: 'live',
          encoded_polyline: '_p~iF~ps|U_ulLnnqC',
        },
      ],
      rewards_weather: {
        summary: 'Light rain',
        temp_c: 11,
        rain_chance_pct: 60,
        precip_type: 'rain',
        is_daily_high: true,
        date_label: 'Saturday',
        indoor_hint: 'All stops are indoors.',
      },
      maps_sources: [
        {
          title: 'Chapter One Books on Google Maps',
          uri: 'https://maps.google.com/?cid=1234567890',
          kind: 'place',
        },
        {
          title: 'Weather on Google Search',
          uri: 'https://www.google.com/search?q=weather+Manchester',
          kind: 'weather',
        },
      ],
    })
    expect(
      validateServer({ type: 'ui_state', tier: 1, state: rewardsState }),
      ajv.errorsText(validateServer.errors),
    ).toBe(true)

    expect(isAllowedMapsLinkUrl('https://maps.google.com/?cid=1234567890')).toBe(true)
    expect(isAllowedMapsLinkUrl('https://www.google.com/search?q=weather+Manchester')).toBe(false)
    expect(isAllowedMapsAttributionUrl('https://www.google.com/search?q=weather+Manchester')).toBe(
      true,
    )
    expect(isAllowedMapsAttributionUrl('https://www.google.com/maps#frag1234567890')).toBe(false)
    expect(isAllowedMapsAttributionUrl('https://evil.example/maps/?cid=1234567890')).toBe(false)

    expect(() =>
      parseUiViewStatePayload({
        seq: 5,
        page: 'rewards',
        rewards_weather: {
          summary: 'Light snow',
          temp_c: 1,
          rain_chance_pct: 80,
          precip_type: 'tornado',
          date_label: 'Saturday',
          indoor_hint: 'All stops are indoors.',
        },
      }),
    ).toThrow(/precip_type/)
    expect(() =>
      parseUiViewStatePayload({
        seq: 5,
        page: 'rewards',
        rewards_weather: {
          summary: 'Light snow',
          temp_c: 1,
          rain_chance_pct: 80,
          is_daily_high: 'true',
          date_label: 'Saturday',
          indoor_hint: 'All stops are indoors.',
        },
      }),
    ).toThrow(/is_daily_high/)

    expect(() =>
      parseUiViewStatePayload({
        seq: 6,
        page: 'rewards',
        rewards_items: {
          'manchester-chapter-one-books': {
            distance_meters: 190.5,
            duration_minutes: 3,
            distance_status: 'live',
            hours_text: 'Open',
            hours_status: 'verified',
          },
        },
      }),
    ).toThrow(/distance_meters/)

    expect(() =>
      parseUiViewStatePayload({
        seq: 6,
        page: 'rewards',
        rewards_items: {
          'manchester-chapter-one-books': {
            distance_meters: 190,
            duration_minutes: 3,
            distance_status: 'live',
            hours_text: 'Open',
            hours_status: 'verified',
            itinerary_role: 'brunch',
          },
        },
      }),
    ).toThrow(/itinerary_role/)

    expect(() =>
      parseUiViewStatePayload({
        seq: 7,
        page: 'rewards',
        maps_sources: [
          {
            title: 'Bad',
            uri: 'https://evil.example/maps/?cid=1234567890',
            kind: 'place',
          },
        ],
      }),
    ).toThrow(/maps_sources/)

    expect(() => serializeClientMsg({ type: 'location', lat: 53.48, lng: null })).toThrow(
      /location frame/,
    )
    expect(() => serializeClientMsg({ type: 'location', lat: 95, lng: 0 })).toThrow(
      /location frame/,
    )
    expect(() =>
      serializeClientMsg({ type: 'location', lat: null, lng: null, grantId: 2 }),
    ).toThrow(/grantId/)
    expect(() =>
      serializeClientMsg({ type: 'location', lat: 53.48, lng: -2.23, grantId: 0 }),
    ).toThrow(/grantId/)

    // Legacy food_and_drink adapts to canonical rewards_categories; privacy cross-field rules reject invalid combinations
    const adaptedFood = parseUiViewStatePayload({
      seq: 8,
      page: 'rewards',
      rewards_category: 'food_and_drink',
      rewards_location_source: 'spoken',
      rewards_origin_coords: { lat: 53.482, lng: -2.236 },
    })
    expect(adaptedFood.rewards_categories).toEqual(['coffee_and_bakery', 'dining'])
    expect(adaptedFood.rewards_origin_coords).toEqual({ lat: 53.482, lng: -2.236 })

    expect(() =>
      parseUiViewStatePayload({
        seq: 9,
        page: 'rewards',
        rewards_location_source: 'browser',
      }),
    ).toThrow(/rewards_location_grant_id/)
    expect(() =>
      parseUiViewStatePayload({
        seq: 9,
        page: 'rewards',
        rewards_location_source: 'browser',
        rewards_location_grant_id: 2,
        rewards_origin_coords: { lat: 53.482, lng: -2.236 },
      }),
    ).toThrow(/rewards_origin_coords/)
    expect(() =>
      parseUiViewStatePayload({
        seq: 9,
        page: 'rewards',
        rewards_location_source: 'spoken',
        rewards_location_grant_id: 2,
      }),
    ).toThrow(/rewards_location_grant_id/)
    expect(() =>
      parseUiViewStatePayload({
        seq: 9,
        page: 'rewards',
        rewards_origin_coords: { lat: 53.482, lng: -2.236 },
      }),
    ).toThrow(/rewards_location_source/)
    expect(() =>
      parseUiViewStatePayload({
        seq: 9,
        page: 'rewards',
        rewards_arrival_leg: {
          to_id: 'manchester-unitom',
          distance_meters: 120,
          duration_minutes: 2,
          distance_status: 'live',
        },
      }),
    ).toThrow(/rewards_location_source/)
  })
})
