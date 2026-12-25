// 「격자 보기」·「표 보기」 단추다.
import { LayoutGrid, Table2 } from 'lucide-react'
import type { RefObject } from 'react'

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/ui/tooltip'

import type { RoundViewMode } from './round-view'

const views = [
  { id: 'grid', label: '격자 보기', icon: LayoutGrid },
  { id: 'table', label: '표 보기', icon: Table2 },
] as const

export function ViewToggle({
  view,
  change,
  pressed,
}: {
  view: RoundViewMode
  change: (view: RoundViewMode) => void
  /** 고른 단추다. */
  pressed?: RefObject<HTMLButtonElement | null>
}) {
  return (
    <TooltipProvider delayDuration={500}>
      <div role="group" aria-label="회차 보기" className="bg-muted flex items-center gap-0.5 rounded-lg p-0.5">
        {views.map(({ id, label, icon: Icon }) => (
          <Tooltip key={id}>
            <TooltipTrigger asChild>
              <button
                type="button"
                ref={view === id ? pressed : undefined}
                aria-label={label}
                aria-pressed={view === id}
                className="text-muted-foreground aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:border-border focus-visible:ring-ring/50 inline-grid h-7 min-w-9 place-items-center rounded-md border border-transparent outline-none focus-visible:ring-3"
                onClick={() => change(id)}
              >
                <Icon className="size-4" aria-hidden="true" />
              </button>
            </TooltipTrigger>
            <TooltipContent>{label}</TooltipContent>
          </Tooltip>
        ))}
      </div>
    </TooltipProvider>
  )
}
