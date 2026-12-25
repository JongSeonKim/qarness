// `workload.changed`를 모아 지금 보이는 뷰 하나만 다시 읽는다.
import type { Query, QueryClient } from '@tanstack/react-query'

import type { WorkloadView } from '@/api/schema.gen'
import type { StreamChange } from '@/api/stream'
import { requireWorkload, restartWorkloadList, workloadKey, type WorkloadList } from '@/api/workload'

/** 첫 신호부터 모으는 시간이다. 그래서 자동 읽기는 이 간격보다 잦지 않다. */
const gatherTime = 1_000

interface Options {
  /** 지금 읽을 수 있는지다. 끊겨서 다시 읽는 동안에는 미룬다. */
  ready: () => boolean
  /** 조회를 다시 읽는다. 이미 읽는 중이면 그 답을 기다린다. */
  reread: (query: Query) => Promise<void>
}

export function createWorkloadRefresh(client: QueryClient, user: string, { ready, reread }: Options) {
  let timer: ReturnType<typeof setTimeout> | undefined
  let reading = false
  let generation = 0
  let seq = 0
  /** 합계가 달라지는 신호가 있었다. */
  let summary = false
  /** 그 신호를 처음 받은 때 담고 있던 쪽 수다. */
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
    // 모으거나 기다리는 사이에 읽은 값이 이미 이 신호를 담았으면 읽지 않는다.
    if (!shown?.isActive() || covers(shown, need)) return
    if (shown === list) {
      // 작업의 구성이나 순서가 바뀌면 첫 페이지부터, 그 밖의 변경은 불러온 페이지를 그대로 읽는다.
      // 신호 뒤에 「다음 작업 보기」를 눌렀으면 늘린 쪽까지 읽는다.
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
    // 돌던 읽기는 끊지 않는다. 끝난 뒤 그 답이 담지 못한 신호를 한 번에 읽는다.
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
