import type { LatestRun } from '@/api/schema.gen'
import { ActionLine } from '@/domain/attempt-marks'
import { attemptState, checkPcLabel, stateLabels } from '@/domain/attempt-state'
import { formatDate, formatDateTime } from '@/ui/date-time'

export type LatestRuns = Map<string, LatestRun> | 'loading' | 'failed'

function mark(run: LatestRun) {
  if (run.status === 'recorded') return null
  if (run.stopping) {
    const text = stateLabels.stop_terminating
    return run.exitUnconfirmed ? { text: `${text} · ${checkPcLabel}`, act: true } : { text, act: false }
  }
  if (run.exitUnconfirmed) return { text: checkPcLabel, act: true }
  return { text: stateLabels[attemptState(run)], act: false }
}

export function LatestRunValue({ runs, tcId }: { runs: LatestRuns; tcId: string }) {
  if (typeof runs === 'string') {
    return (
      <span className="text-muted-foreground text-xs leading-4">
        {runs === 'loading' ? '불러오는 중' : '불러오지 못함'}
      </span>
    )
  }
  const run = runs.get(tcId)
  if (!run) return <span className="muted">—</span>
  const at = run.startedAt ?? run.requestedAt
  const state = mark(run)
  return (
    <div className="flex min-w-0 flex-col items-start gap-1">
      <time dateTime={at} title={formatDateTime(at)}>
        {formatDate(at)}
      </time>
      {state &&
        (state.act ? (
          <ActionLine text={state.text} />
        ) : (
          <span className="text-muted-foreground text-xs leading-4">{state.text}</span>
        ))}
    </div>
  )
}
