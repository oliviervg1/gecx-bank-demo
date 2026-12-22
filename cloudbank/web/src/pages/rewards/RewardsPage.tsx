import { use, useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, LocateFixed, MapPin, X } from 'lucide-react'
import { AgentContext } from '../../agent/AgentProvider'
import { useBankingViewState } from '../../agent/BankingViewStateProvider'
import type { RewardsCanonicalCategoryId, RewardsViewId } from '../../agent/protocol'
import { MapsSourcesList } from '../../components/MapsSourcesList'
import {
  SegmentedTabPanels,
  SegmentedTabs,
  type SegmentedTabItem,
} from '../../components/SegmentedTabs'
import {
  REWARDS_CATALOG,
  buildManualItineraryPlan,
  findCitySlug,
  formatOfferSummary,
  getAvailableCategoriesForCity,
  getMerchantById,
  getMerchantsForCity,
  getRewardsCategoryLabel,
  getRewardsCityList,
  getTodayRewardsDayKey,
  haversineMeters,
  joinNaturalList,
  resolveCitySlug,
  type RewardsCatalog,
  type RewardsDayKey,
  type RewardsItineraryRole,
  type RewardsMerchant,
} from '../../data/rewardsCatalog'
import { usePersona } from '../../personas/PersonaProvider'
import { RewardsItineraryView } from './RewardsItineraryView'
import { RewardsMap } from './RewardsMap'
import { RewardsOfferList } from './RewardsOfferList'

const REWARDS_TABS: ReadonlyArray<SegmentedTabItem<RewardsViewId>> = [
  { id: 'nearby', label: 'Nearby Offers' },
  { id: 'itinerary', label: 'Walking Itinerary' },
]

// Matches POST /api/maps/static-url 6-marker ceiling so map pins and list rows stay 1:1 aligned.
const MAX_VISIBLE_REWARDS_MERCHANTS = 6
const ORIGIN_RELEVANCE_RADIUS_METERS = 25_000

export function buildManualItineraryPrompt(opts: {
  selectedCategories: readonly RewardsCanonicalCategoryId[]
  activeCitySlug: string
  cityDisplayName: string
  confirmedSpokenArea: string
  confirmedSpokenCitySlug: string
  isOriginRelevantToViewedArea: boolean
}): string {
  const categoriesClause =
    opts.selectedCategories.length > 0
      ? joinNaturalList(opts.selectedCategories.map((c) => getRewardsCategoryLabel(c)))
      : 'a balanced mix of all categories'

  let locationClause: string
  if (opts.confirmedSpokenArea && opts.confirmedSpokenCitySlug === opts.activeCitySlug) {
    locationClause = `near ${opts.confirmedSpokenArea}`
  } else if (opts.isOriginRelevantToViewedArea) {
    locationClause = 'near my shared location'
  } else {
    locationClause = `in ${opts.cityDisplayName}`
  }

  return `Build a walking itinerary for ${categoriesClause} ${locationClause}.`
}

interface RewardsPageProps {
  catalog?: RewardsCatalog
  manualDayKey?: RewardsDayKey
}

export function RewardsPage({ catalog = REWARDS_CATALOG, manualDayKey }: RewardsPageProps = {}) {
  const { persona } = usePersona()
  const agent = use(AgentContext)
  const {
    rewardsView,
    rewardsCategories,
    rewardsCity,
    rewardsAreaLabel,
    rewardsLocationSource,
    rewardsTravelMode,
    rewardsSampleOffers,
    rewardsOutOfAreaNote,
    rewardsMerchantIds,
    rewardsSelectedMerchantId,
    rewardsItems,
    rewardsArrivalLeg,
    rewardsOriginCoords,
    rewardsItineraryLegs,
    rewardsWeather,
    rewardsMapsSources,
    rewardsHasLiveAgentData,
    confirmedSpokenArea,
    confirmedSpokenCity,
    setRewardsView,
    toggleRewardsCategory,
    setRewardsCity,
    selectRewardsMerchant,
  } = useBankingViewState()

  const [pinOptInGrantId, setPinOptInGrantId] = useState<number | null>(null)
  const [pageState, setPageState] = useState<{ key: string; page: number }>({
    key: '',
    page: 0,
  })

  const cityList = useMemo(() => getRewardsCityList(catalog), [catalog])
  const activeCitySlug = useMemo(
    () => resolveCitySlug(rewardsCity, persona, catalog),
    [rewardsCity, persona, catalog],
  )
  const confirmedSpokenCitySlug = useMemo(
    () => (confirmedSpokenCity ? findCitySlug(confirmedSpokenCity, catalog) : ''),
    [confirmedSpokenCity, catalog],
  )
  const activeCityMeta = catalog.cities[activeCitySlug]
  const cityDisplayName = activeCityMeta?.display_name ?? rewardsCity ?? 'Local'
  const availableCityCategories = useMemo(
    () => getAvailableCategoriesForCity(activeCitySlug, catalog),
    [activeCitySlug, catalog],
  )
  const activeAreaLabel =
    rewardsAreaLabel ||
    (confirmedSpokenArea && confirmedSpokenCitySlug === activeCitySlug
      ? confirmedSpokenArea
      : '') ||
    activeCityMeta?.area_label ||
    cityDisplayName

  const effectiveManualDayKey = manualDayKey ?? getTodayRewardsDayKey()

  const manualItineraryPlan = useMemo(
    () =>
      !rewardsHasLiveAgentData && rewardsView === 'itinerary'
        ? buildManualItineraryPlan(
            activeCitySlug,
            rewardsCategories,
            catalog,
            effectiveManualDayKey,
          )
        : [],
    [
      rewardsHasLiveAgentData,
      rewardsView,
      activeCitySlug,
      rewardsCategories,
      catalog,
      effectiveManualDayKey,
    ],
  )

  const manualPlannedRoles = useMemo<Record<string, RewardsItineraryRole>>(() => {
    const roles: Record<string, RewardsItineraryRole> = {}
    for (const item of manualItineraryPlan) {
      roles[item.merchant.id] = item.role
    }
    return roles
  }, [manualItineraryPlan])

  const allDisplayedMerchants = useMemo<RewardsMerchant[]>(() => {
    if (rewardsHasLiveAgentData) {
      const resolved: RewardsMerchant[] = []
      for (const id of rewardsMerchantIds) {
        const m = getMerchantById(id, catalog)
        if (m) resolved.push(m)
      }
      return resolved
    }
    if (rewardsView === 'itinerary') {
      return manualItineraryPlan.map((item) => item.merchant)
    }
    return getMerchantsForCity(activeCitySlug, rewardsCategories, catalog)
  }, [
    rewardsHasLiveAgentData,
    rewardsMerchantIds,
    rewardsView,
    manualItineraryPlan,
    activeCitySlug,
    rewardsCategories,
    catalog,
  ])

  const categoriesKey = rewardsCategories.join(',')
  const listContextKey = `${rewardsHasLiveAgentData ? 'live' : 'manual'}:${rewardsView}:${activeCitySlug}:${categoriesKey}:${allDisplayedMerchants.map((m) => m.id).join(',')}`
  const totalPages = Math.max(
    1,
    Math.ceil(allDisplayedMerchants.length / MAX_VISIBLE_REWARDS_MERCHANTS),
  )
  const rawPage = pageState.key === listContextKey ? pageState.page : 0
  const currentPage = Math.min(rawPage, totalPages - 1)
  const pageStart = currentPage * MAX_VISIBLE_REWARDS_MERCHANTS
  const visibleMerchants = useMemo(
    () => allDisplayedMerchants.slice(pageStart, pageStart + MAX_VISIBLE_REWARDS_MERCHANTS),
    [allDisplayedMerchants, pageStart],
  )

  const locationStatus = agent?.locationStatus ?? 'unchanged'
  const locationCoords = agent?.locationCoords ?? null
  const locationGrantId = agent?.locationGrantId ?? null
  const locationRequestPending = agent?.locationRequestPending ?? false
  const locationError = agent?.locationError ?? null

  const activeGrantId =
    locationStatus === 'set' &&
    locationCoords !== null &&
    typeof locationGrantId === 'number' &&
    locationGrantId > 0
      ? locationGrantId
      : null

  // Only offer the optional approximate browser pin when browser location applies to the viewed area
  // (requiring 25 km proximity for both live browser-origin views and manual browsing).
  const isWithinViewedArea =
    locationCoords !== null &&
    (visibleMerchants.length > 0
      ? visibleMerchants.some(
          (m) =>
            haversineMeters(locationCoords.lat, locationCoords.lng, m.lat, m.lng) <=
            ORIGIN_RELEVANCE_RADIUS_METERS,
        )
      : activeCityMeta
        ? haversineMeters(
            locationCoords.lat,
            locationCoords.lng,
            activeCityMeta.center_lat,
            activeCityMeta.center_lng,
          ) <= ORIGIN_RELEVANCE_RADIUS_METERS
        : false)

  const isOriginRelevantToViewedArea =
    activeGrantId !== null &&
    (!rewardsHasLiveAgentData || rewardsLocationSource === 'browser') &&
    isWithinViewedArea

  const showBrowserOriginPin =
    isOriginRelevantToViewedArea &&
    activeGrantId !== null &&
    pinOptInGrantId === activeGrantId

  // Single source- and grant-bound coordinate & arrival geometry policy:
  // - Browser GPS: withhold BOTH origin pin and rewardsArrivalLeg unless showBrowserOriginPin is explicitly enabled for activeGrantId.
  // - Confirmed spoken/persona area: render coarse 3dp rewardsOriginCoords and rewardsArrivalLeg automatically on itinerary views.
  const isConfirmedNonBrowserItinerary =
    rewardsHasLiveAgentData &&
    rewardsView === 'itinerary' &&
    (rewardsLocationSource === 'spoken' || rewardsLocationSource === 'persona')

  const mapOriginCoords = isConfirmedNonBrowserItinerary
    ? rewardsOriginCoords
    : showBrowserOriginPin
      ? locationCoords
      : null

  const mapShowOriginPin = isConfirmedNonBrowserItinerary
    ? rewardsOriginCoords !== null
    : showBrowserOriginPin

  const mapArrivalLeg =
    rewardsView !== 'itinerary'
      ? null
      : isConfirmedNonBrowserItinerary
        ? rewardsArrivalLeg
        : rewardsLocationSource === 'browser' && showBrowserOriginPin
          ? rewardsArrivalLeg
          : null

  const hasLiveRoutes =
    rewardsHasLiveAgentData &&
    (Object.keys(rewardsItems).length > 0 ||
      rewardsItineraryLegs.length > 0 ||
      rewardsArrivalLeg !== null)

  const isSampleOffers = rewardsHasLiveAgentData
    ? rewardsSampleOffers
    : catalog.catalog_mode === 'sample_demo'
  const offerSummary = formatOfferSummary(catalog, allDisplayedMerchants)

  const handleBuildLiveItinerary =
    agent && !rewardsHasLiveAgentData
      ? () => {
          const prompt = buildManualItineraryPrompt({
            selectedCategories: rewardsCategories,
            activeCitySlug,
            cityDisplayName,
            confirmedSpokenArea,
            confirmedSpokenCitySlug,
            isOriginRelevantToViewedArea,
          })
          agent.submitText(prompt)
        }
      : undefined

  const handleRetryWalkingRoute =
    agent && rewardsHasLiveAgentData && rewardsView === 'itinerary'
      ? () => {
          agent.submitText('Please try loading the full walking route again.')
        }
      : undefined

  return (
    <div className="pb-6">
      {/* Editorial Page Header */}
      <div className="pt-4 pb-3 border-b border-brand-divider">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-[0.6875rem] uppercase tracking-[0.08em] text-brand-muted font-medium">
            {activeAreaLabel}
          </div>
          {isSampleOffers && (
            <span
              data-testid="rewards-sample-badge"
              className="text-[0.6875rem] font-semibold text-brand-gold-text"
            >
              {offerSummary} · Demo preview
            </span>
          )}
        </div>
        <h1
          tabIndex={-1}
          className="text-[1.5rem] font-bold tracking-[-0.02em] text-brand-text mt-1 leading-tight"
        >
          Local Rewards
        </h1>

        {/* Opt-in, informed, revocable browser geolocation control */}
        {agent?.requestBrowserLocation && agent.clearBrowserLocation && (
          <div className="mt-3 space-y-2" data-testid="rewards-location-bar">
            <div className="flex flex-wrap items-center gap-2">
              {locationStatus === 'set' ? (
                <>
                  <button
                    type="button"
                    data-testid="use-my-location-btn"
                    disabled={locationRequestPending}
                    onClick={agent.requestBrowserLocation}
                    className="min-h-11 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-brand-green bg-[#faf9f6] text-[0.75rem] font-semibold text-brand-green hover:bg-white transition-colors disabled:opacity-50"
                  >
                    <LocateFixed size={14} aria-hidden="true" />
                    <span>
                      {locationRequestPending ? 'Updating location…' : 'Update location'}
                    </span>
                  </button>
                  <button
                    type="button"
                    data-testid="clear-location-btn"
                    onClick={() => {
                      setPinOptInGrantId(null)
                      agent.clearBrowserLocation?.()
                    }}
                    className="min-h-11 inline-flex items-center gap-1 px-3 py-2 rounded-lg border border-brand-border-strong bg-white text-[0.75rem] font-medium text-brand-text hover:border-brand-green transition-colors"
                  >
                    <X size={13} aria-hidden="true" />
                    <span>Clear location</span>
                  </button>
                  {isOriginRelevantToViewedArea && activeGrantId !== null && (
                    <button
                      type="button"
                      data-testid="toggle-origin-pin-btn"
                      aria-pressed={showBrowserOriginPin}
                      onClick={() =>
                        setPinOptInGrantId((prev) =>
                          prev === activeGrantId ? null : activeGrantId,
                        )
                      }
                      className={
                        'min-h-11 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border text-[0.75rem] font-medium transition-colors ' +
                        (showBrowserOriginPin
                          ? 'border-brand-green bg-brand-green text-white'
                          : 'border-brand-border-strong bg-white text-brand-text hover:border-brand-green')
                      }
                    >
                      <MapPin size={13} aria-hidden="true" />
                      <span>
                        {showBrowserOriginPin
                          ? 'Approximate map pin: On (~110 m)'
                          : 'Show approximate pin on map (~110 m)'}
                      </span>
                    </button>
                  )}
                </>
              ) : (
                <button
                  type="button"
                  data-testid="use-my-location-btn"
                  disabled={locationRequestPending}
                  onClick={agent.requestBrowserLocation}
                  className="min-h-11 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-brand-border-strong bg-[#faf9f6] text-[0.75rem] font-semibold text-brand-green hover:bg-white hover:border-brand-green transition-colors disabled:opacity-50"
                >
                  <LocateFixed size={14} aria-hidden="true" />
                  <span>{locationRequestPending ? 'Locating…' : 'Use my location'}</span>
                </button>
              )}
            </div>
            <p
              data-testid="rewards-location-disclosure"
              className="text-[0.75rem] text-brand-muted leading-snug"
            >
              {locationStatus === 'set'
                ? 'Sharing your browser location with the Cloudbank concierge and Google Maps for this session to find nearby venues and routes. Your approximate map pin stays off unless enabled above. Clear anytime or name any UK area in chat.'
                : 'Optional for this session: share your browser location with the Cloudbank concierge and Google Maps to find nearby venues and routes. Your approximate map pin stays off unless you enable it. Clear anytime or name any UK area in chat.'}
            </p>
            {locationError && (
              <p
                role="status"
                data-testid="rewards-location-error"
                className="text-[0.75rem] text-brand-danger leading-snug"
              >
                {locationError}
              </p>
            )}
          </div>
        )}

        {/* Dynamic city switcher from active rewards_merchants.json */}
        {cityList.length > 1 && (
          <div
            role="group"
            aria-label="Choose a participating city"
            className="mt-3 flex flex-wrap gap-1.5"
          >
            {cityList.map(({ slug, meta }) => {
              const active = slug === activeCitySlug
              return (
                <button
                  key={slug}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setRewardsCity(meta.display_name)}
                  className={
                    'min-h-11 px-3 py-2 rounded-lg border text-[0.75rem] font-medium transition-colors ' +
                    (active
                      ? 'border-brand-green bg-[#faf9f6] text-brand-green font-semibold'
                      : 'border-brand-divider bg-white text-brand-muted hover:text-brand-text hover:border-brand-border-strong')
                  }
                >
                  {meta.display_name}
                </button>
              )
            })}
          </div>
        )}

        {/* Segmented toggle: Nearby Offers vs Walking Itinerary */}
        <SegmentedTabs
          idPrefix="rewards"
          ariaLabel="Local rewards view"
          tabs={REWARDS_TABS}
          activeId={rewardsView}
          onSelect={setRewardsView}
        />
      </div>

      {/* Out-of-area guidance note */}
      {rewardsOutOfAreaNote && (
        <div
          role="status"
          data-testid="rewards-out-of-area-note"
          className="py-3 border-b border-brand-divider text-[0.8125rem] text-brand-text leading-snug"
        >
          {rewardsOutOfAreaNote}
        </div>
      )}

      {/* Map (direct Google Static Map when configured, editorial SVG fallback otherwise) */}
      <RewardsMap
        merchants={visibleMerchants}
        mode={rewardsView}
        travelMode={rewardsTravelMode}
        arrivalLeg={mapArrivalLeg}
        itineraryLegs={rewardsItineraryLegs}
        selectedMerchantId={rewardsSelectedMerchantId}
        originCoords={mapOriginCoords}
        showOriginPin={mapShowOriginPin}
        areaLabel={activeAreaLabel}
        hasLiveRoutes={hasLiveRoutes}
        onRetryWalkingRoute={handleRetryWalkingRoute}
      />

      {/* Active view panel */}
      <SegmentedTabPanels
        idPrefix="rewards"
        tabs={REWARDS_TABS}
        activeId={rewardsView}
        renderPanel={(tabId) =>
          tabId === 'itinerary' ? (
            <RewardsItineraryView
              stops={visibleMerchants}
              itemsById={rewardsItems}
              plannedRoles={rewardsHasLiveAgentData ? undefined : manualPlannedRoles}
              manualDayKey={effectiveManualDayKey}
              arrivalLeg={mapArrivalLeg}
              showArrivalInfo={isConfirmedNonBrowserItinerary || showBrowserOriginPin}
              legs={rewardsItineraryLegs}
              weather={rewardsWeather}
              selectedMerchantId={rewardsSelectedMerchantId}
              onSelectMerchant={selectRewardsMerchant}
              areaLabel={activeAreaLabel}
              cityDisplayName={cityDisplayName}
              onBuildLiveItinerary={handleBuildLiveItinerary}
            />
          ) : (
            <RewardsOfferList
              merchants={visibleMerchants}
              itemsById={rewardsItems}
              manualDayKey={effectiveManualDayKey}
              availableCategories={availableCityCategories}
              selectedCategories={rewardsCategories}
              onToggleCategory={toggleRewardsCategory}
              selectedMerchantId={rewardsSelectedMerchantId}
              onSelectMerchant={selectRewardsMerchant}
              travelMode={rewardsTravelMode}
              cityDisplayName={cityDisplayName}
            />
          )
        }
      />

      {/* Consistent pagination when a city has more than 6 venues so list rows and map pins stay 1:1 aligned */}
      {totalPages > 1 && (
        <div
          data-testid="rewards-pagination"
          className="mt-3 pt-2 flex flex-wrap items-center justify-between gap-2 text-[0.75rem] text-brand-muted"
        >
          <span className="tabular-nums">
            Showing {pageStart + 1}–{pageStart + visibleMerchants.length} of{' '}
            {allDisplayedMerchants.length} venues
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={currentPage <= 0}
              onClick={() =>
                setPageState({ key: listContextKey, page: Math.max(0, currentPage - 1) })
              }
              className="min-h-11 inline-flex items-center gap-1 px-3 py-2 rounded-lg border border-brand-border-strong bg-white text-[0.75rem] font-medium text-brand-text hover:border-brand-green disabled:opacity-40"
            >
              <ChevronLeft size={14} aria-hidden="true" />
              <span>Previous</span>
            </button>
            <button
              type="button"
              disabled={currentPage >= totalPages - 1}
              onClick={() =>
                setPageState({
                  key: listContextKey,
                  page: Math.min(totalPages - 1, currentPage + 1),
                })
              }
              className="min-h-11 inline-flex items-center gap-1 px-3 py-2 rounded-lg border border-brand-border-strong bg-white text-[0.75rem] font-medium text-brand-text hover:border-brand-green disabled:opacity-40"
            >
              <span>Next</span>
              <ChevronRight size={14} aria-hidden="true" />
            </button>
          </div>
        </div>
      )}

      {/* Persistent Google Maps attribution disclosure & source links on the Rewards surface */}
      <MapsSourcesList
        sources={rewardsMapsSources}
        testId="rewards-page-maps-sources"
        className="mt-4 pt-3 border-t border-brand-divider space-y-2"
        disclosureText="Live venue hours, walking routes, and weather may use Google Maps data. Review the linked sources below."
      />
    </div>
  )
}
