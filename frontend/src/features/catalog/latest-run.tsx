import type { LatestRun } from '@/api/schema.gen'
import { ActionLine, exitUnconfirmedText } from '@/domain/attempt-marks'
import { attemptState, stateLabels } from '@/domain/attempt-state'
import { formatDate, formatDateTime } from '@/ui/date-time'

/** 목록이 읽어 둔 TC별 최근 실행이다. 읽은 값이 없으면 읽는 중이거나 읽지 못한 것이다. */
export type LatestRuns = Map<string, LatestRun> | 'loading' | 'failed'

/** 판정이 있는 실행은 날짜만 둔다. 중단을 요청한 뒤의 단계는 목록에서 나누지 않는다. */
function mark(run: LatestRun) {
  if (run.status === 'recorded') return null
  if (run.stopping) {
    const text = stateLabels.stop_terminating
    return run.exitUnconfirmed ? { text: `${text} · ${exitUnconfirmedText}`, act: true } : { text, act: false }
  }
  if (run.exitUnconfirmed) return { text: exitUnconfirmedText, act: true }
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
