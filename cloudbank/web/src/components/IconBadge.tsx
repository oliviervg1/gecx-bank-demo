import type { ComponentType, HTMLAttributes } from 'react'
import type { LucideProps } from 'lucide-react'

export type IconTone = 'green' | 'gold' | 'muted'

const TONE_STYLES: Record<IconTone, { background: string; color: string }> = {
  green: { background: 'rgba(10, 77, 53, 0.08)', color: '#0a4d35' },
  gold: { background: 'rgba(184, 137, 46, 0.12)', color: '#8a6318' },
  muted: { background: 'rgba(99, 97, 91, 0.10)', color: '#63615b' },
}

interface Props extends Omit<HTMLAttributes<HTMLDivElement>, 'children'> {
  icon: ComponentType<LucideProps>
  tone: IconTone
}

export function IconBadge({
  icon: Icon,
  tone,
  className,
  style,
  ...rest
}: Props) {
  const tones = TONE_STYLES[tone]
  return (
    <div
      {...rest}
      className={`w-10 h-10 rounded-full flex items-center justify-center shrink-0 ${className ?? ''}`}
      style={{
        backgroundColor: tones.background,
        color: tones.color,
        ...style,
      }}
    >
      <Icon size={18} strokeWidth={1.75} aria-hidden="true" />
    </div>
  )
}
