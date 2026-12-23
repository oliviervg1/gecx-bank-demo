import { useMemo } from 'react'
import { ExternalLink } from 'lucide-react'
import { isAllowedGoogleMapsUrl, type MapsSourceItem } from '../agent/protocol'

interface MapsSourcesListProps {
  sources: readonly MapsSourceItem[]
  disclosureText: string
  testId: string
  className?: string
}

export function MapsSourcesList({
  sources,
  disclosureText,
  testId,
  className = 'mt-2.5 pt-2 border-t border-brand-divider space-y-1.5',
}: MapsSourcesListProps) {
  const validSources = useMemo(() => {
    const seen = new Set<string>()
    const out: MapsSourceItem[] = []
    for (const src of sources) {
      if (!isAllowedGoogleMapsUrl(src.uri, { allowSearch: true }) || seen.has(src.uri)) continue
      seen.add(src.uri)
      out.push(src)
    }
    return out
  }, [sources])

  if (validSources.length === 0) return null

  return (
    <div className={className} data-testid={testId}>
      <p className="text-[0.6875rem] text-brand-muted leading-snug">{disclosureText}</p>
      <div className="flex flex-wrap gap-1.5">
        {validSources.map((src) => (
          <a
            key={src.uri}
            href={src.uri}
            target="_blank"
            rel="noopener noreferrer"
            className="min-h-11 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-brand-border-strong bg-white text-[0.75rem] font-medium text-brand-green hover:underline break-words"
          >
            <span className="break-words">{src.title}</span>
            <ExternalLink size={12} aria-hidden="true" className="shrink-0" />
          </a>
        ))}
      </div>
    </div>
  )
}
