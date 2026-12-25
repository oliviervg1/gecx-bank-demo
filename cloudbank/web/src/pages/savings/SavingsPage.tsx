import { useMemo } from 'react'
import { useFixture } from '../../data/useFixture'
import { usePersona } from '../../personas/PersonaProvider'
import { useBankingViewState } from '../../agent/BankingViewStateProvider'
import {
  AmountPresetPicker,
  SectionLabel,
  StatRow,
  formatMonthlyPresetLabel,
} from '../../components/BankingPrimitives'
import { formatBps, formatGBPFromPence } from '../../util/currency'
import { computeSavingsComparison, halfUp } from '../../util/savingsMath'
import { formatMonthsDuration } from '../../util/mortgageMath'

const EXTRA_PRESETS_PENCE = [0, 4500, 10000, 20000] as const
const TARGET_PRESETS_PENCE = [0, 1500000, 2500000, 3500000] as const

export function SavingsPage() {
  const fixture = useFixture()
  const { demoDate } = usePersona()
  const {
    savings: { extraMonthlyPence, customTargetPence },
    setExtraMonthlyPence,
    setCustomTargetPence,
  } = useBankingViewState()

  const savings = fixture.accounts.savings

  const comparison = useMemo(
    () =>
      computeSavingsComparison(savings, demoDate, extraMonthlyPence, customTargetPence),
    [savings, demoDate, extraMonthlyPence, customTargetPence],
  )

  const progressBps =
    comparison.target_pence > 0
      ? Math.min(10_000, halfUp(savings.balance_pence * 10_000, comparison.target_pence))
      : 10_000
  const progressPercent = Math.min(100, Math.trunc(progressBps / 100))

  return (
    <div className="pb-6">
      <div className="pt-4 pb-4 border-b border-brand-divider">
        <div className="text-[0.6875rem] uppercase tracking-[0.08em] text-brand-muted font-medium">
          {savings.name}
        </div>
        <h1
          tabIndex={-1}
          className="text-[1.375rem] font-bold tracking-[-0.02em] text-brand-text mt-1 leading-tight"
        >
          {savings.goal_name}
        </h1>
      </div>

      {/* Balance & Rate Summary */}
      <div className="py-4 border-b border-brand-divider">
        <div className="flex items-baseline justify-between gap-2">
          <div>
            <h2 className="text-[0.6875rem] uppercase tracking-[0.08em] text-brand-muted font-medium">
              Current Pot Balance
            </h2>
            <div className="text-[1.875rem] font-bold tracking-[-0.02em] text-brand-text tabular-nums mt-1 leading-none">
              {formatGBPFromPence(savings.balance_pence)}
            </div>
          </div>
          <div className="text-right tabular-nums">
            <div className="text-[1rem] font-bold text-brand-green">
              {formatBps(savings.aer_bps)} AER
            </div>
            <div className="text-[0.75rem] text-brand-muted">
              {formatBps(savings.gross_rate_bps)} gross p.a. (variable)
            </div>
          </div>
        </div>

        {/* Accessible Goal Progress Bar */}
        <div className="mt-4">
          <div className="flex items-center justify-between text-[0.75rem] text-brand-muted tabular-nums mb-1.5">
            <span>Progress ({formatBps(progressBps)})</span>
            <span>
              Target:{' '}
              <strong className="font-semibold text-brand-text">
                {formatGBPFromPence(comparison.target_pence)}
              </strong>
            </span>
          </div>
          <div
            role="progressbar"
            aria-label={`${savings.goal_name} savings progress`}
            aria-valuenow={progressPercent}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-2 w-full rounded-full bg-[#eceae3] overflow-hidden"
          >
            <div
              className="h-full bg-brand-green transition-all motion-reduce:transition-none"
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        </div>

        <dl className="mt-3 grid grid-cols-2 gap-3 pt-3 border-t border-brand-divider text-[0.8125rem] tabular-nums">
          <div>
            <dt className="text-[0.6875rem] uppercase tracking-[0.06em] text-brand-muted">
              Regular monthly deposit
            </dt>
            <dd className="font-semibold text-brand-text mt-0.5">
              {formatGBPFromPence(savings.monthly_contribution_pence)}/mo
            </dd>
          </div>
          <div>
            <dt className="text-[0.6875rem] uppercase tracking-[0.06em] text-brand-muted">
              12-Month Balance Interest
            </dt>
            <dd className="font-semibold text-brand-text mt-0.5">
              +{formatGBPFromPence(comparison.annual_interest_on_balance_pence)}/yr
            </dd>
          </div>
        </dl>
      </div>

      {/* Interactive Goal Projection Calculator (synced with ui_view_state) */}
      <div className="py-4 border-b border-brand-divider" data-testid="savings-calculator">
        <AmountPresetPicker
          title="Extra Monthly Contribution"
          groupLabel="Extra monthly contribution"
          presets={EXTRA_PRESETS_PENCE}
          valuePence={extraMonthlyPence}
          onChangePence={setExtraMonthlyPence}
          formatPresetLabel={formatMonthlyPresetLabel}
          valueDisplay={`+${formatGBPFromPence(extraMonthlyPence)}/mo`}
          chipClassName="px-3 py-1.5"
          customInput={{
            id: 'savings-extra-input',
            label: 'Custom extra (£/mo):',
            step: 1,
            containerClassName: 'mt-3 flex items-center gap-2',
            labelClassName: 'text-[0.75rem] text-brand-muted shrink-0',
          }}
        />

        {/* Custom Goal Target Selector */}
        <div className="mt-4 pt-3 border-t border-brand-divider">
          <AmountPresetPicker
            title="Try a different goal"
            titleAs="div"
            groupLabel="Try a different goal"
            presets={TARGET_PRESETS_PENCE}
            valuePence={customTargetPence}
            onChangePence={setCustomTargetPence}
            formatPresetLabel={(pence) =>
              pence === 0
                ? `Goal (${formatGBPFromPence(savings.goal_target_pence)})`
                : formatGBPFromPence(pence)
            }
            sortWithValue={false}
            chipClassName="px-2.5 py-1"
          />
        </div>
      </div>

      {/* Exact Goal Timeline Results */}
      <div className="pt-4" aria-live="polite" aria-atomic="true" data-testid="savings-timeline-results">
        <SectionLabel className="mb-2">Projected Goal Timeline</SectionLabel>

        {comparison.unreachable ? (
          <div className="p-3.5 rounded-xl border border-brand-gold-text/50 bg-[#fcf9f2] text-[0.8125rem] text-brand-text">
            At {formatGBPFromPence(savings.monthly_contribution_pence + extraMonthlyPence)}/mo, reaching{' '}
            {formatGBPFromPence(comparison.target_pence)} takes over 50 years. Increase your monthly contribution to reach this target sooner.
          </div>
        ) : comparison.projected_months === 0 ? (
          <div className="p-3.5 rounded-xl border border-brand-green/40 bg-[#f6faf8] text-[0.8125rem] text-brand-text">
            Your current balance of {formatGBPFromPence(savings.balance_pence)} already meets the{' '}
            {formatGBPFromPence(comparison.target_pence)} target.
          </div>
        ) : (
          <dl className="divide-y divide-brand-divider border-t border-b border-brand-divider tabular-nums">
            <StatRow
              label="Projected completion"
              value={`${comparison.target_label} (${comparison.projected_months} ${comparison.projected_months === 1 ? 'month' : 'months'})`}
              valueClassName="text-[0.9375rem] font-bold text-brand-green"
            />
            <StatRow
              label="Baseline timeline"
              value={
                comparison.baseline_months !== null
                  ? `${comparison.baseline_months} months (${formatMonthsDuration(comparison.baseline_months)})`
                  : 'Over 50 years'
              }
              valueClassName="text-[0.875rem] font-medium text-brand-text"
            />
            {extraMonthlyPence > 0 && (
              <StatRow
                label="Goal reached"
                value={`${comparison.months_saved} ${comparison.months_saved === 1 ? 'month' : 'months'} sooner`}
                valueClassName="text-[0.875rem] font-semibold text-brand-gold-text"
              />
            )}
            <StatRow
              label="Total monthly deposit"
              value={`${formatGBPFromPence(savings.monthly_contribution_pence + extraMonthlyPence)}/mo`}
            />
            <StatRow
              label="Interest earned to goal"
              value={`+${formatGBPFromPence(comparison.total_interest_earned_pence)}`}
            />
          </dl>
        )}
      </div>
    </div>
  )
}
