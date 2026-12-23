import {
  createContext,
  startTransition,
  use,
  useCallback,
  useMemo,
  useReducer,
  type ReactNode,
} from 'react'
import type {
  MapsSourceItem,
  RewardsArrivalLegState,
  RewardsCanonicalCategoryId,
  RewardsItemState,
  RewardsItineraryLegState,
  RewardsLocationSource,
  RewardsOriginCoords,
  RewardsTravelMode,
  RewardsViewId,
  RewardsWeatherState,
  UiViewStatePayload,
  WireAnomalyStatus,
} from './protocol'
import { REWARDS_CANONICAL_CATEGORIES, REWARDS_CATALOG } from '../data/rewardsCatalog'
import type { SpendingPeriod } from '../util/demoClock'
import { formatCategoryLabel, vendorsEqual } from '../util/spendingViews'
import { usePageOptional, ALL_PAGES, type PageId } from '../pages/PageProvider'

export type SpendingView =
  | 'overview'
  | 'category'
  | 'vendor'
  | 'trend'
  | 'subscriptions'

export type AnomalyStatus = '' | 'confirmed' | 'unrecognised'
export type MortgageSubview = 'overview' | 'overpay' | 'rates'

export interface SpendingViewState {
  view: SpendingView
  period?: SpendingPeriod
  category?: string
  vendor?: string
  highlightVendor?: string
  anomalyByVendor?: Record<string, WireAnomalyStatus>
}

export interface SpendingSlice {
  view: SpendingView
  period: SpendingPeriod
  category: string | undefined
  vendor: string | undefined
  highlightVendor: string
  anomalyByVendor: Record<string, WireAnomalyStatus>
}

export interface SavingsSlice {
  extraMonthlyPence: number
  customTargetPence: number
}

export interface MortgageSlice {
  subview: MortgageSubview
  monthlyOverpaymentPence: number
  lumpSumOverpaymentPence: number
}

export interface RewardsSlice {
  view: RewardsViewId
  categories: RewardsCanonicalCategoryId[]
  city: string
  areaLabel: string
  locationSource: RewardsLocationSource
  travelMode: RewardsTravelMode
  sampleOffers: boolean
  outOfAreaNote: string
  merchantIds: string[]
  selectedMerchantId: string
  items: Record<string, RewardsItemState>
  arrivalLeg: RewardsArrivalLegState | null
  originCoords: RewardsOriginCoords | null
  itineraryLegs: RewardsItineraryLegState[]
  weather: RewardsWeatherState | null
  mapsSources: MapsSourceItem[]
  hasLiveAgentData: boolean
  confirmedSpokenArea: string
  confirmedSpokenCity: string
}

interface BankingViewReducerState {
  spending: SpendingSlice
  savings: SavingsSlice
  mortgage: MortgageSlice
  rewards: RewardsSlice
  navigationAnnouncement: string
}

const INITIAL_BANKING_VIEW_STATE: BankingViewReducerState = {
  spending: {
    view: 'overview',
    period: 'this_month',
    category: undefined,
    vendor: undefined,
    highlightVendor: '',
    anomalyByVendor: {},
  },
  savings: {
    extraMonthlyPence: 0,
    customTargetPence: 0,
  },
  mortgage: {
    subview: 'overview',
    monthlyOverpaymentPence: 0,
    lumpSumOverpaymentPence: 0,
  },
  rewards: {
    view: 'nearby',
    categories: [],
    city: '',
    areaLabel: '',
    locationSource: 'persona',
    travelMode: 'WALK',
    sampleOffers: REWARDS_CATALOG.catalog_mode === 'sample_demo',
    outOfAreaNote: '',
    merchantIds: [],
    selectedMerchantId: '',
    items: {},
    arrivalLeg: null,
    originCoords: null,
    itineraryLegs: [],
    weather: null,
    mapsSources: [],
    hasLiveAgentData: false,
    confirmedSpokenArea: '',
    confirmedSpokenCity: '',
  },
  navigationAnnouncement: '',
}

type BankingViewAction =
  | { type: 'SET_VIEW'; next: SpendingViewState }
  | { type: 'SET_PERIOD'; period: SpendingPeriod }
  | { type: 'SET_EXTRA_MONTHLY_PENCE'; pence: number }
  | { type: 'SET_CUSTOM_TARGET_PENCE'; pence: number }
  | { type: 'SET_MORTGAGE_SUBVIEW'; subview: MortgageSubview }
  | { type: 'SET_MONTHLY_OVERPAYMENT_PENCE'; pence: number }
  | { type: 'SET_LUMP_SUM_OVERPAYMENT_PENCE'; pence: number }
  | { type: 'SET_REWARDS_VIEW'; view: RewardsViewId }
  | { type: 'TOGGLE_REWARDS_CATEGORY'; category: RewardsCanonicalCategoryId | 'all' }
  | { type: 'SET_REWARDS_CITY'; city: string }
  | { type: 'SELECT_REWARDS_MERCHANT'; merchantId: string }
  | { type: 'INVALIDATE_LIVE_REWARDS_FOR_LOCATION_CHANGE' }
  | { type: 'APPLY_SERVER_UI_STATE'; payload: UiViewStatePayload }
  | { type: 'RESET_UI_STATE' }

function normalizeCanonicalCategories(
  categories: readonly RewardsCanonicalCategoryId[],
): RewardsCanonicalCategoryId[] {
  const present = new Set(categories)
  return REWARDS_CANONICAL_CATEGORIES.filter((c) => present.has(c))
}

function clearLiveRewardsData(rewards: RewardsSlice): RewardsSlice {
  return {
    ...rewards,
    areaLabel: '',
    locationSource: 'persona',
    travelMode: 'WALK',
    outOfAreaNote: '',
    merchantIds: [],
    selectedMerchantId: '',
    items: {},
    arrivalLeg: null,
    originCoords: null,
    itineraryLegs: [],
    weather: null,
    mapsSources: [],
    hasLiveAgentData: false,
  }
}

function upsertVendorAnomalyStatus(
  current: Record<string, WireAnomalyStatus>,
  vendor: string,
  status: AnomalyStatus,
): Record<string, WireAnomalyStatus> {
  if (!vendor) return current
  const next: Record<string, WireAnomalyStatus> = {}
  for (const [k, v] of Object.entries(current)) {
    if (!vendorsEqual(k, vendor)) {
      next[k] = v
    }
  }
  if (status === 'confirmed' || status === 'unrecognised') {
    next[vendor] = status
  }
  return next
}

function mergeAnomalyByVendorMap(
  current: Record<string, WireAnomalyStatus>,
  incoming?: Record<string, WireAnomalyStatus>,
  highlightVendor?: string,
  scalarStatus?: AnomalyStatus,
): Record<string, WireAnomalyStatus> {
  let next = current
  if (incoming) {
    for (const [vendor, status] of Object.entries(incoming)) {
      next = upsertVendorAnomalyStatus(next, vendor, status)
    }
  }
  if (highlightVendor && (scalarStatus === 'confirmed' || scalarStatus === 'unrecognised')) {
    next = upsertVendorAnomalyStatus(next, highlightVendor, scalarStatus)
  }
  return next
}

export function resolveAnomalyStatusForVendor(
  vendor: string,
  anomalyByVendor: Record<string, WireAnomalyStatus>,
): AnomalyStatus {
  for (const [k, v] of Object.entries(anomalyByVendor)) {
    if (vendorsEqual(k, vendor)) {
      return v
    }
  }
  return ''
}

export function describeUiNavigation(payload: UiViewStatePayload): string {
  switch (payload.page) {
    case 'home':
      return 'Showing Home: Accounts Overview'
    case 'profile':
      return 'Showing Profile'
    case 'savings':
      return 'Showing Savings'
    case 'mortgage':
      if (payload.subview === 'overpay') return 'Showing Mortgage: Overpay'
      if (payload.subview === 'rates') return 'Showing Mortgage: Fixed Rates'
      return 'Showing Mortgage: Overview'
    case 'rewards':
      return payload.rewards_view === 'itinerary'
        ? 'Showing Rewards: Walking Itinerary'
        : 'Showing Rewards: Nearby Offers'
    case 'spending': {
      const nextView = payload.view ?? 'overview'
      if (nextView === 'subscriptions') return 'Showing Spending: Subscriptions'
      if (nextView === 'trend') return 'Showing Spending: 3-Month Trend'
      if (nextView === 'category' && payload.category) {
        return `Showing Spending: ${formatCategoryLabel(payload.category) || 'Category'}`
      }
      if (nextView === 'vendor' && payload.vendor) {
        return `Showing Spending: ${payload.vendor}`
      }
      return 'Showing Spending: Overview'
    }
  }
}

function applySpendingUiState(
  spending: SpendingSlice,
  payload: UiViewStatePayload,
  mergedAnomalies: Record<string, WireAnomalyStatus>,
): SpendingSlice {
  return {
    view: payload.view ?? 'overview',
    period: payload.period ?? spending.period,
    category: payload.category,
    vendor: payload.vendor,
    highlightVendor: payload.highlight_vendor ?? '',
    anomalyByVendor: mergedAnomalies,
  }
}

function applySavingsUiState(savings: SavingsSlice, payload: UiViewStatePayload): SavingsSlice {
  return {
    extraMonthlyPence:
      typeof payload.extra_monthly_pence === 'number'
        ? Math.max(0, payload.extra_monthly_pence)
        : savings.extraMonthlyPence,
    customTargetPence:
      typeof payload.custom_target_pence === 'number'
        ? Math.max(0, payload.custom_target_pence)
        : 0,
  }
}

function applyMortgageUiState(mortgage: MortgageSlice, payload: UiViewStatePayload): MortgageSlice {
  return {
    subview: payload.subview ?? mortgage.subview,
    monthlyOverpaymentPence:
      typeof payload.monthly_overpayment_pence === 'number'
        ? Math.max(0, payload.monthly_overpayment_pence)
        : mortgage.monthlyOverpaymentPence,
    lumpSumOverpaymentPence:
      typeof payload.lump_sum_overpayment_pence === 'number'
        ? Math.max(0, payload.lump_sum_overpayment_pence)
        : mortgage.lumpSumOverpaymentPence,
  }
}

function applyRewardsUiState(rewards: RewardsSlice, payload: UiViewStatePayload): RewardsSlice {
  const nextCity = payload.rewards_city ?? rewards.city
  const nextSource = payload.rewards_location_source ?? rewards.locationSource
  const nextArea = payload.rewards_area_label ?? ''
  const nextOutNote = payload.rewards_out_of_area_note ?? ''

  let confirmedSpokenArea = rewards.confirmedSpokenArea
  let confirmedSpokenCity = rewards.confirmedSpokenCity
  if (payload.rewards_location_source === 'spoken' && nextArea && !nextOutNote) {
    confirmedSpokenArea = nextArea
    confirmedSpokenCity = nextCity
  } else if (
    payload.rewards_location_source === 'browser' ||
    payload.rewards_location_source === 'persona'
  ) {
    confirmedSpokenArea = ''
    confirmedSpokenCity = ''
  }

  return {
    view: payload.rewards_view ?? rewards.view,
    categories:
      payload.rewards_categories !== undefined
        ? normalizeCanonicalCategories(payload.rewards_categories)
        : [],
    city: nextCity,
    areaLabel: nextArea,
    locationSource: nextSource,
    travelMode: payload.rewards_travel_mode ?? 'WALK',
    sampleOffers: payload.rewards_sample_offers ?? REWARDS_CATALOG.catalog_mode === 'sample_demo',
    outOfAreaNote: nextOutNote,
    merchantIds: payload.rewards_merchant_ids ?? [],
    selectedMerchantId: payload.rewards_selected_merchant_id ?? '',
    items: payload.rewards_items ?? {},
    arrivalLeg: payload.rewards_arrival_leg ?? null,
    originCoords: payload.rewards_origin_coords ?? null,
    itineraryLegs: payload.rewards_itinerary_legs ?? [],
    weather: payload.rewards_weather ?? null,
    mapsSources: payload.maps_sources ?? [],
    hasLiveAgentData: true,
    confirmedSpokenArea,
    confirmedSpokenCity,
  }
}

function bankingViewReducer(
  state: BankingViewReducerState,
  action: BankingViewAction,
): BankingViewReducerState {
  switch (action.type) {
    case 'SET_VIEW': {
      const { next } = action
      return {
        ...state,
        spending: {
          view: next.view,
          category: next.category,
          vendor: next.vendor,
          period: next.period !== undefined ? next.period : state.spending.period,
          highlightVendor:
            next.highlightVendor !== undefined
              ? next.highlightVendor
              : state.spending.highlightVendor,
          anomalyByVendor: mergeAnomalyByVendorMap(
            state.spending.anomalyByVendor,
            next.anomalyByVendor,
          ),
        },
      }
    }
    case 'SET_PERIOD':
      return { ...state, spending: { ...state.spending, period: action.period } }
    case 'SET_EXTRA_MONTHLY_PENCE':
      return {
        ...state,
        savings: { ...state.savings, extraMonthlyPence: Math.max(0, Math.trunc(action.pence)) },
      }
    case 'SET_CUSTOM_TARGET_PENCE':
      return {
        ...state,
        savings: { ...state.savings, customTargetPence: Math.max(0, Math.trunc(action.pence)) },
      }
    case 'SET_MORTGAGE_SUBVIEW':
      return { ...state, mortgage: { ...state.mortgage, subview: action.subview } }
    case 'SET_MONTHLY_OVERPAYMENT_PENCE':
      return {
        ...state,
        mortgage: {
          ...state.mortgage,
          monthlyOverpaymentPence: Math.max(0, Math.trunc(action.pence)),
        },
      }
    case 'SET_LUMP_SUM_OVERPAYMENT_PENCE':
      return {
        ...state,
        mortgage: {
          ...state.mortgage,
          lumpSumOverpaymentPence: Math.max(0, Math.trunc(action.pence)),
        },
      }
    case 'SET_REWARDS_VIEW': {
      // Preserve confirmedSpokenArea & confirmedSpokenCity across manual tab switches.
      const base =
        state.rewards.view !== action.view && state.rewards.hasLiveAgentData
          ? clearLiveRewardsData(state.rewards)
          : state.rewards
      return { ...state, rewards: { ...base, view: action.view } }
    }
    case 'TOGGLE_REWARDS_CATEGORY': {
      // Preserve confirmedSpokenArea & confirmedSpokenCity across manual category toggles.
      const categories =
        action.category === 'all'
          ? []
          : state.rewards.categories.includes(action.category)
            ? state.rewards.categories.filter((c) => c !== action.category)
            : normalizeCanonicalCategories([...state.rewards.categories, action.category])
      return {
        ...state,
        rewards: { ...clearLiveRewardsData(state.rewards), categories },
      }
    }
    case 'SET_REWARDS_CITY':
      return {
        ...state,
        rewards: {
          ...clearLiveRewardsData(state.rewards),
          city: action.city,
          categories: [],
          confirmedSpokenArea: '',
          confirmedSpokenCity: '',
        },
      }
    case 'SELECT_REWARDS_MERCHANT':
      return {
        ...state,
        rewards: { ...state.rewards, selectedMerchantId: action.merchantId },
      }
    case 'INVALIDATE_LIVE_REWARDS_FOR_LOCATION_CHANGE':
      if (
        !state.rewards.hasLiveAgentData &&
        !state.rewards.confirmedSpokenArea &&
        !state.rewards.confirmedSpokenCity
      ) {
        return state
      }
      return {
        ...state,
        rewards: {
          ...clearLiveRewardsData(state.rewards),
          confirmedSpokenArea: '',
          confirmedSpokenCity: '',
        },
      }
    case 'APPLY_SERVER_UI_STATE': {
      const { payload } = action
      const mergedAnomalies = mergeAnomalyByVendorMap(
        state.spending.anomalyByVendor,
        payload.anomaly_by_vendor,
        payload.highlight_vendor ?? payload.vendor,
        payload.anomaly_status,
      )
      return {
        navigationAnnouncement: describeUiNavigation(payload),
        spending:
          payload.page === 'spending'
            ? applySpendingUiState(state.spending, payload, mergedAnomalies)
            : { ...state.spending, anomalyByVendor: mergedAnomalies },
        savings:
          payload.page === 'savings' ? applySavingsUiState(state.savings, payload) : state.savings,
        mortgage:
          payload.page === 'mortgage'
            ? applyMortgageUiState(state.mortgage, payload)
            : state.mortgage,
        rewards:
          payload.page === 'rewards' ? applyRewardsUiState(state.rewards, payload) : state.rewards,
      }
    }
    case 'RESET_UI_STATE':
      return INITIAL_BANKING_VIEW_STATE
  }
}

export interface BankingViewStateContextValue {
  spending: SpendingSlice
  savings: SavingsSlice
  mortgage: MortgageSlice
  rewards: RewardsSlice
  navigationAnnouncement: string
  getVendorAnomalyStatus: (vendor: string) => AnomalyStatus
  setView: (next: SpendingViewState) => void
  setPeriod: (period: SpendingPeriod) => void
  setExtraMonthlyPence: (pence: number) => void
  setCustomTargetPence: (pence: number) => void
  setMortgageSubview: (subview: MortgageSubview) => void
  setMonthlyOverpaymentPence: (pence: number) => void
  setLumpSumOverpaymentPence: (pence: number) => void
  setRewardsView: (view: RewardsViewId) => void
  toggleRewardsCategory: (category: RewardsCanonicalCategoryId | 'all') => void
  setRewardsCity: (city: string) => void
  selectRewardsMerchant: (merchantId: string) => void
  invalidateLiveRewardsForLocationChange: () => void
  applyServerUiState: (payload: UiViewStatePayload) => void
  resetUiState: () => void
}

const BankingViewStateContext = createContext<BankingViewStateContextValue | null>(null)

export function BankingViewStateProvider({ children }: { children: ReactNode }) {
  const pageCtx = usePageOptional()
  const navigateTo = pageCtx?.navigateTo
  const [state, dispatch] = useReducer(bankingViewReducer, INITIAL_BANKING_VIEW_STATE)

  const setView = useCallback((next: SpendingViewState) => {
    dispatch({ type: 'SET_VIEW', next })
  }, [])
  const setPeriod = useCallback((period: SpendingPeriod) => {
    dispatch({ type: 'SET_PERIOD', period })
  }, [])
  const setExtraMonthlyPence = useCallback((pence: number) => {
    dispatch({ type: 'SET_EXTRA_MONTHLY_PENCE', pence })
  }, [])
  const setCustomTargetPence = useCallback((pence: number) => {
    dispatch({ type: 'SET_CUSTOM_TARGET_PENCE', pence })
  }, [])
  const setMortgageSubview = useCallback((subview: MortgageSubview) => {
    dispatch({ type: 'SET_MORTGAGE_SUBVIEW', subview })
  }, [])
  const setMonthlyOverpaymentPence = useCallback((pence: number) => {
    dispatch({ type: 'SET_MONTHLY_OVERPAYMENT_PENCE', pence })
  }, [])
  const setLumpSumOverpaymentPence = useCallback((pence: number) => {
    dispatch({ type: 'SET_LUMP_SUM_OVERPAYMENT_PENCE', pence })
  }, [])
  const setRewardsView = useCallback((view: RewardsViewId) => {
    dispatch({ type: 'SET_REWARDS_VIEW', view })
  }, [])
  const toggleRewardsCategory = useCallback((category: RewardsCanonicalCategoryId | 'all') => {
    dispatch({ type: 'TOGGLE_REWARDS_CATEGORY', category })
  }, [])
  const setRewardsCity = useCallback((city: string) => {
    dispatch({ type: 'SET_REWARDS_CITY', city })
  }, [])
  const selectRewardsMerchant = useCallback((merchantId: string) => {
    dispatch({ type: 'SELECT_REWARDS_MERCHANT', merchantId })
  }, [])
  const invalidateLiveRewardsForLocationChange = useCallback(() => {
    dispatch({ type: 'INVALIDATE_LIVE_REWARDS_FOR_LOCATION_CHANGE' })
  }, [])

  const getVendorAnomalyStatus = useCallback(
    (vendor: string): AnomalyStatus =>
      resolveAnomalyStatusForVendor(vendor, state.spending.anomalyByVendor),
    [state.spending.anomalyByVendor],
  )

  const applyServerUiState = useCallback(
    (payload: UiViewStatePayload) => {
      startTransition(() => {
        if (navigateTo && (ALL_PAGES as readonly string[]).includes(payload.page)) {
          navigateTo(payload.page as PageId)
        }
        dispatch({ type: 'APPLY_SERVER_UI_STATE', payload })
      })
    },
    [navigateTo],
  )

  const resetUiState = useCallback(() => {
    startTransition(() => {
      if (navigateTo) navigateTo('home')
      dispatch({ type: 'RESET_UI_STATE' })
    })
  }, [navigateTo])

  const value = useMemo<BankingViewStateContextValue>(
    () => ({
      spending: state.spending,
      savings: state.savings,
      mortgage: state.mortgage,
      rewards: state.rewards,
      navigationAnnouncement: state.navigationAnnouncement,
      getVendorAnomalyStatus,
      setView,
      setPeriod,
      setExtraMonthlyPence,
      setCustomTargetPence,
      setMortgageSubview,
      setMonthlyOverpaymentPence,
      setLumpSumOverpaymentPence,
      setRewardsView,
      toggleRewardsCategory,
      setRewardsCity,
      selectRewardsMerchant,
      invalidateLiveRewardsForLocationChange,
      applyServerUiState,
      resetUiState,
    }),
    [
      state,
      getVendorAnomalyStatus,
      setView,
      setPeriod,
      setExtraMonthlyPence,
      setCustomTargetPence,
      setMortgageSubview,
      setMonthlyOverpaymentPence,
      setLumpSumOverpaymentPence,
      setRewardsView,
      toggleRewardsCategory,
      setRewardsCity,
      selectRewardsMerchant,
      invalidateLiveRewardsForLocationChange,
      applyServerUiState,
      resetUiState,
    ],
  )

  return <BankingViewStateContext value={value}>{children}</BankingViewStateContext>
}

export function useBankingViewState(): BankingViewStateContextValue {
  const ctx = use(BankingViewStateContext)
  if (!ctx) {
    throw new Error('useBankingViewState must be used within <BankingViewStateProvider>')
  }
  return ctx
}
