import type { Query, QueryClient } from '@tanstack/react-query'

import type { WorkloadView } from '@/api/schema.gen'
import type { StreamChange } from '@/api/stream'
import { requireWorkload, restartWorkloadList, workloadKey, type WorkloadList } from '@/api/workload'

// 신호가 계속 와도 조회가 밀리지 않도록 첫 신호부터 시간을 잰다.
const gatherTime = 1_000

interface Options {
  ready: () => boolean
  reread: (query: Query) => Promise<void>
}

export function createWorkloadRefresh(client: QueryClient, user: string, { ready, reread }: Options) {
  let timer: ReturnType<typeof setTimeout> | undefined
  let reading = false
  let generation = 0
  let seq = 0
  let summary = false
  // 신호를 모으는 동안 사용자가 페이지를 더 펼쳤는지 구분할 기준이다.
  let shownPages = 1

  const find = (view: WorkloadView) => client.getQueryCache().find({ queryKey: workloadKey(user, view), exact: true })

  const held = () => client.getQueryData<WorkloadList>(workloadKey(user, 'jobs'))
  const covers = (query: Query | undefined, need: number) =>
    ((query?.state.data as { selfSeq?: number } | undefined)?.selfSeq ?? -1) >= need

  function schedule() {
    if (!timer && !reading && seq) timer = setTimeout(() => void run(), gatherTime)
  }

  async function read(need: number, totals: boolean) {
    // 목록을 읽다가 닫아도 닫힌 칩이 옛 합계에 머물지 않게 표시해 둔다.
    if (totals && !covers(find('summary'), need)) {
      void client.invalidateQueries({ queryKey: workloadKey(user, 'summary'), exact: true, refetchType: 'none' })
    }
    const list = find('jobs')
    const shown = list?.isActive() ? list : find('summary')
    if (!shown?.isActive() || covers(shown, need)) return
    if (shown === list) {
      // 신호가 온 뒤 사용자가 더 펼친 페이지까지 초기화하면 방금 요청한 작업이 사라진다.
      if (totals && (held()?.pages ?? 1) <= shownPages) restartWorkloadList(client, user)
      return reread(shown)
    }
    // 닫힌 칩은 합계만 본다. 단계만 바뀐 신호로는, 아직 못 읽은 것이 있을 때만 읽는다.
    if (shown.state.isInvalidated || shown.state.data === undefined) return reread(shown)
  }

  async function run() {
    timer = undefined
    if (!ready()) return schedule()
    const current = generation
    reading = true
    // 진행 중인 조회가 반영한 신호까지 다시 읽지 않도록 응답을 기다린 뒤 순번을 비교한다.
    await client.refetchQueries({ queryKey: ['workload', user], fetchStatus: 'fetching' }, { cancelRefetch: false })
    if (current !== generation) return
    const need = seq
    const totals = summary
    seq = 0
    summary = false
    await read(need, totals)
    if (current !== generation) return
    reading = false
    schedule()
  }

  return {
    note(change: StreamChange) {
      requireWorkload(client, user, change.version)
      seq = Math.max(seq, change.seq)
      if (change.impact === 'summary') {
        if (!summary) shownPages = held()?.read ?? 1
        summary = true
      }
      schedule()
    },
    /** 연결을 다시 열면 열린 화면을 모두 읽으므로 모은 신호를 버린다. */
    close() {
      generation += 1
      clearTimeout(timer)
      timer = undefined
      reading = false
      seq = 0
      summary = false
    },
  }
}
