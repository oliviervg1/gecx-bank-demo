import { useMemo, type ReactNode } from 'react'
import { formatGBPFromPence, parsePoundsInputToPence } from '../util/currency'

export function formatMonthlyPresetLabel(pence: number): string {
  if (pence === 0) return '+£0'
  return pence % 100 === 0 ? `+£${pence / 100}/mo` : `+${formatGBPFromPence(pence)}/mo`
}

interface SectionLabelProps {
  as?: 'h2' | 'div'
  weight?: 'medium' | 'semibold'
  className?: string
  children: ReactNode
}

export function SectionLabel({
  as = 'h2',
  weight = 'semibold',
  className = '',
  children,
}: SectionLabelProps) {
  const Tag = as
  const weightClass = weight === 'medium' ? 'font-medium' : 'font-semibold'
  return (
    <Tag
      className={`text-[0.6875rem] uppercase tracking-[0.08em] text-brand-muted ${weightClass} ${className}`.trim()}
    >
      {children}
    </Tag>
  )
}

interface StatRowProps {
  label: string
  value: ReactNode
  valueClassName?: string
}

export function StatRow({
  label,
  value,
  valueClassName = 'text-[0.875rem] font-semibold text-brand-text',
}: StatRowProps) {
  return (
    <div className="flex items-center justify-between py-2.5">
      <dt className="text-[0.8125rem] text-brand-muted">{label}</dt>
      <dd className={valueClassName}>{value}</dd>
    </div>
  )
}

interface CustomPoundsInputConfig {
  id: string
  label: string
  step: number
  containerClassName?: string
  labelClassName?: string
}

interface AmountPresetPickerProps {
  title: string
  titleAs?: 'h2' | 'div'
  groupLabel: string
  presets: readonly number[]
  valuePence: number
  onChangePence: (pence: number) => void
  formatPresetLabel: (pence: number) => string
  valueDisplay?: ReactNode
  valueTestId?: string
  sortWithValue?: boolean
  chipClassName?: string
  customInput?: CustomPoundsInputConfig
}

export function AmountPresetPicker({
  title,
  titleAs = 'h2',
  groupLabel,
  presets,
  valuePence,
  onChangePence,
  formatPresetLabel,
  valueDisplay,
  valueTestId,
  sortWithValue = true,
  chipClassName = 'px-2.5 py-1.5',
  customInput,
}: AmountPresetPickerProps) {
  const options = useMemo(() => {
    const list = [...presets]
    if (valuePence > 0 && !list.includes(valuePence)) {
      list.push(valuePence)
      if (sortWithValue) {
        list.sort((a, b) => a - b)
      }
    }
    return list
  }, [presets, valuePence, sortWithValue])

  return (
    <>
      {valueDisplay !== undefined ? (
        <div className="flex items-center justify-between mb-2">
          <SectionLabel as={titleAs}>{title}</SectionLabel>
          <span
            data-testid={valueTestId}
            className="text-[0.8125rem] font-semibold text-brand-green tabular-nums"
          >
            {valueDisplay}
          </span>
        </div>
      ) : (
        <SectionLabel as={titleAs} className="mb-2">
          {title}
        </SectionLabel>
      )}

      <div className="flex flex-wrap gap-1.5" role="group" aria-label={groupLabel}>
        {options.map((pence) => {
          const active = valuePence === pence
          return (
            <button
              key={pence}
              type="button"
              aria-pressed={active}
              data-active={active}
              onClick={() => onChangePence(pence)}
              className={
                `min-h-9 ${chipClassName} rounded-lg text-[0.75rem] font-semibold border transition-colors tabular-nums ` +
                (active
                  ? 'bg-brand-green text-white border-brand-green'
                  : 'bg-white text-brand-text border-brand-border-strong hover:bg-[#faf9f6]')
              }
            >
              {formatPresetLabel(pence)}
            </button>
          )
        })}
      </div>

      {customInput && (
        <div className={customInput.containerClassName ?? 'mt-2.5 flex items-center gap-2'}>
          <label
            htmlFor={customInput.id}
            className={customInput.labelClassName ?? 'text-[0.75rem] text-brand-muted'}
          >
            {customInput.label}
          </label>
          <input
            id={customInput.id}
            type="number"
            min="0"
            step={String(customInput.step)}
            value={valuePence > 0 ? valuePence / 100 : ''}
            placeholder="0"
            onChange={(e) => onChangePence(parsePoundsInputToPence(e.target.value))}
            className="min-h-9 w-28 px-2.5 py-1 rounded-lg border border-brand-border-strong bg-white text-[0.8125rem] text-brand-text tabular-nums focus:border-brand-green"
          />
        </div>
      )}
    </>
  )
}
