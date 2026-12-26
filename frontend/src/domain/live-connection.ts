// 탭 하나의 변경 신호 연결이다. 연결·다시 열기·신호에 맞춘 다시 읽기를 여기서 한다.
// 화면은 어느 프로젝트를 보는지 알리고(`follow`), 상태를 구독한다.
import { onlineManager, type Query, type QueryClient } from '@tanstack/react-query'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { isUnreachable, SessionErrorDuringEdit } from '@/api/accounts'
import { discardRounds } from '@/api/rounds'
import { openStream, type ResetReason, type StreamChange } from '@/api/stream'
import { cancelWorkloadReads } from '@/api/workload'

import { createHighlightGate } from './highlight-gate'
import { createWorkloadRefresh } from './workload-refresh'

const tabReturnGrace = 3_000
const silenceLimit = 10_000
/** 다시 여는 간격(초)이다. 마지막 값을 되풀이한다. */
const reopenSeconds = [1, 2, 4, 8, 16, 30]
/** 한꺼번에 온 신호를 모으는 시간이다. */
const gatherTime = 50
/** 다시 읽기가 이보다 오래 걸리면 끊긴 것으로 본다. */
const readLimit = 30_000

export interface LiveState {
  /** 끊겼거나, 다시 열어 읽는 중이다. */
  lost: boolean
  /** 숨은 탭에서 새로 끊기거나 탭으로 돌아온 직후에는 쓰기만 막고 끊김을 표시하지 않는다. */
  quiet: boolean
  /** 다시 연 뒤 열린 화면을 읽는 중이거나, 사람이 누른 다시 시도를 기다린다. */
  reconnecting: boolean
  /** 끊긴 때 화면에 적용돼 있던 값의 시각이다. */
  lostAsOf: number
  /** 연결을 열었거나 열지 못했다. 커서를 주지 않는 조회는 이때부터 읽는다. */
  ready: boolean
}

export interface Followed {
  project: string
  /** 조회가 준 이어받을 위치와 그 프로젝트·개인 순번이다. 없으면 지금부터 받는다. */
  cursor?: string
  seq?: number
  self?: number
  /** 화면이 처음 읽기를 마쳤다. 그 전에는 새 연결을 열지 않는다. */
  settled: boolean
}

interface Received {
  change: StreamChange
  cursor: string
  /** 받을 때 읽는 중이던 조회다. */
  reading: Set<string>
}

type Phase = 'connecting' | 'live' | 'lost' | 'resyncing'
type Need = Partial<Record<StreamChange['scope'], number>>

/** 이 신호로 다시 읽어야 하는 조회인지다. `batch`는 함께 적용하는 신호다. */
function matches(query: Query, user: string, { change, reading }: Received, batch: Received[]) {
  const [kind, owner, third, part, round, run] = query.queryKey as (string | undefined)[]
  if (owner !== user) return false
  if (change.scope === 'self') {
    if (kind === 'inbox') return change.type === 'inbox.changed'
    // `workload.changed`는 따로 모아 읽는다.
    // 홈은 받은 일의 건수를 회차와 한 번에 읽는다.
    if (change.type === 'inbox.changed') return kind === 'rounds' && part === 'home'
    return kind === 'daemon-environment' && change.type.startsWith('daemon.')
  }
  const { type, entityId, projectId } = change
  if (kind !== 'rounds' || third !== projectId) return false
  // S8의 최근 실행과 실행 이력은 여러 회차를 함께 읽는다.
  if (part === 'case-runs' || part === 'case-history') return type === 'run.changed'
  const ofRound = type === 'round.changed'
  if (!ofRound && type !== 'run.changed' && type !== 'review.changed') return false
  if (part === 'list' || part === 'home') return true
  if (part === 'run') return ofRound ? round === entityId : run === entityId
  const data = query.state.data as { roundId: string; cases?: { attempts: { runId: string }[] }[] } | undefined
  // 아직 읽는 중이면 어느 회차인지 모른다. 읽은 순번으로 다시 가린다.
  if (!data) return true
  if (ofRound) return data.roundId === entityId
  if (data.cases?.some((item) => item.attempts.some((attempt) => attempt.runId === entityId))) return true
  // 목록에 없는 Run은 건너뛴다. 새 Run을 만들면 그 회차의 신호가 함께 온다.
  // 다만 읽던 답이나 함께 온 회차 신호로 읽는 값은 이 Run을 담고도 이 순번보다 앞설 수 있다.
  return (
    reading.has(query.queryHash) ||
    query.state.fetchStatus !== 'idle' ||
    batch.some((other) => other.change.type === 'round.changed' && other.change.entityId === data.roundId)
  )
}

/** 읽어 둔 값이 이 순번까지 반영했는지다. 순번이 없는 조회는 알 수 없어 다시 읽는다. */
function covers(query: Query, need: Need) {
  const data = query.state.data as { projectSeq?: number; selfSeq?: number } | undefined
  return (
    (need.project === undefined || (data?.projectSeq ?? -1) >= need.project) &&
    (need.self === undefined || (data?.selfSeq ?? -1) >= need.self)
  )
}

const failedToReach = (query: Query) =>
  query.state.fetchStatus === 'paused' || (query.state.status === 'error' && isUnreachable(query.state.error))

function within<T>(limit: number, work: Promise<T>) {
  let timer: ReturnType<typeof setTimeout>
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('timeout')), limit)
  })
  return Promise.race([work, late]).finally(() => clearTimeout(timer))
}

export function createLiveConnection(client: QueryClient, user: string) {
  const follows = new Set<Followed>()
  const listeners = new Set<() => void>()
  let phase: Phase = 'connecting'
  let state: LiveState = { lost: false, quiet: false, reconnecting: false, lostAsOf: 0, ready: false }
  let running = false
  /** 다시 로그인하기를 기다린다. 신호 연결을 열지 않는다. */
  let paused = false
  /** 연 연결의 프로젝트다. 개인 신호만 받으면 null, 연 적이 없으면 undefined다. */
  let project: string | null | undefined
  let close: (() => void) | null = null
  /** 연결을 새로 열거나 닫을 때마다 늘어난다. 앞 연결의 일은 버린다. */
  let generation = 0
  /** 화면에 적용한 마지막 위치다. */
  let applied: string | null = null
  /** 서버가 앞 위치를 받지 않아, 지금부터 받고 모두 다시 읽는다. */
  let fromHead = false
  let failures = 0
  /** 마지막으로 끊긴 시각이다. */
  let lostAt = 0
  let pending: Received[] = []
  let pumping = false
  let silence: ReturnType<typeof setTimeout> | undefined
  let reopening: ReturnType<typeof setTimeout> | undefined
  let gathering: ReturnType<typeof setTimeout> | undefined
  /** 간격을 두고 읽는 조회(`meta.liveEvery`)의 밀린 읽기다. */
  const held = new Map<string, { need: Need; timer?: ReturnType<typeof setTimeout> }>()
  let quietTimer: ReturnType<typeof setTimeout> | undefined
  let stopWatchingReads: (() => void) | undefined
  let hidden = false
  let stopWatching: (() => void) | null = null
  const highlights = createHighlightGate()
  const isLost = () => phase === 'lost' || phase === 'resyncing'
  const workload = createWorkloadRefresh(client, user, {
    ready: () => phase === 'live',
    async reread(query) {
      // 숨은 탭은 읽지 않는다. 돌아오면 연결을 다시 열며 모두 읽는다.
      if (hidden) return
      const current = generation
      if (!(await reachedAll([refetch(query)])) && current === generation) drop()
    },
  })

  /** 연결을 열었거나 열지 못한 뒤에만 부른다. */
  function publish(next: Partial<Pick<LiveState, 'reconnecting' | 'lostAsOf' | 'quiet'>>) {
    const merged = { ...state, ...next, lost: isLost(), ready: true }
    if (
      merged.lost === state.lost &&
      merged.quiet === state.quiet &&
      merged.reconnecting === state.reconnecting &&
      merged.lostAsOf === state.lostAsOf &&
      merged.ready === state.ready
    )
      return
    state = merged
    listeners.forEach((listener) => listener())
  }

  const wanted = () => [...follows].at(-1)

  function disconnect() {
    generation += 1
    close?.()
    close = null
    pending = []
    // 앞 연결의 읽기는 새 연결의 적용을 막지 않는다.
    pumping = false
    highlights.close()
    workload.close()
    clearTimeout(silence)
    clearTimeout(reopening)
    clearTimeout(gathering)
    held.forEach(({ timer }) => clearTimeout(timer))
    held.clear()
  }

  function heard() {
    clearTimeout(silence)
    if (!hidden) silence = setTimeout(() => drop(), silenceLimit)
  }

  function connect() {
    disconnect()
    const current = generation
    const follow = wanted()
    project = follow?.project ?? null
    if (phase !== 'lost') applied = fromHead ? null : (follow?.cursor ?? null)
    const after = fromHead ? null : applied
    let opened = false
    const mine =
      <A extends unknown[]>(handle: (...args: A) => void) =>
      (...args: A) => {
        if (current === generation) handle(...args)
      }
    heard()
    close = openStream(
      { projectId: project, after },
      {
        open: mine(() => {
          opened = true
          heard()
          if (phase === 'lost') return void resync()
          fromHead = false
          phase = 'live'
          publish({ reconnecting: false, quiet: false })
          // 지금부터 받으면 먼저 읽은 값 뒤의 변경을 모른다. 이어받으면 그 위치까지 읽었다고 순번으로 알 수 있는 값만 둔다.
          if (after && follow) catchUp(follow)
          void client.invalidateQueries({
            predicate: (query) =>
              (query.state.data !== undefined || query.state.fetchStatus !== 'idle') &&
              isLive(query) &&
              !(after && follow && resumes(query, follow)),
          })
          pump()
        }),
        change: mine((change: StreamChange, cursor: string) => {
          heard()
          if (change.type === 'workload.changed') workload.note(change)
          const fetching = client.getQueryCache().findAll({ predicate: isLive, fetchStatus: 'fetching' })
          pending.push({ change, cursor, reading: new Set(fetching.map((query) => query.queryHash)) })
          clearTimeout(gathering)
          gathering = setTimeout(pump, gatherTime)
        }),
        heartbeat: mine(heard),
        reset: mine((reason: ResetReason) => {
          // 지금부터 다시 여는 것까지 거절되면 간격을 두고 연다.
          const again = fromHead
          applied = null
          fromHead = true
          drop({ now: !again })
          if (reason === 'scope_changed') {
            if (project) discardRounds(client, user, project)
            // 접근이 바뀌었으면 이전 합계와 목록을 지운 뒤 읽는다.
            void client.resetQueries({ queryKey: ['workload', user] })
          }
          probe()
        }),
        error: mine(() => {
          drop()
          // 열지 못한 까닭이 권한이나 세션이면 화면의 조회가 알려 준다.
          if (!opened) probe()
        }),
      },
    )
  }

  const isLive = (query: Query) => {
    const [kind, owner] = query.queryKey
    return (
      owner === user && (kind === 'daemon-environment' || kind === 'rounds' || kind === 'workload' || kind === 'inbox')
    )
  }

  function probe() {
    void client.refetchQueries({ type: 'active', predicate: isLive }, { cancelRefetch: false })
  }

  /** 읽고 서버에 닿았는지다. 이미 읽는 중이면 그 답을 기다린다. */
  function refetch(query: Query) {
    return client
      .refetchQueries({ queryKey: query.queryKey, exact: true }, { cancelRefetch: false })
      .then(() => !failedToReach(query))
  }

  /** 읽는 중이면 그 답을 기다렸다가, 답이 `need`보다 앞선 값이면 한 번 더 읽는다. */
  async function reread(query: Query, need: Need) {
    if (query.state.fetchStatus !== 'idle') {
      await refetch(query)
      if (covers(query, need)) return true
    }
    return refetch(query)
  }

  /** 다시 읽기를 모두 마쳤는지다. 서버에 닿지 않았거나 너무 늦으면 false다. */
  async function reachedAll(work: Promise<boolean>[]) {
    const results = await within(readLimit, Promise.all(work)).catch(() => [false])
    return results.every(Boolean)
  }

  /** 이어받은 연결에서 순번으로 가리는 조회인지다. 나머지는 연결을 열 때 모두 다시 읽는다. */
  function resumes(query: Query, { self }: Followed) {
    const [kind] = query.queryKey
    if (kind === 'rounds') return true
    // `/me/daemon`에는 순번이 없다. 보이지 않는 조회는 이미 반영했을 때만 그대로 둔다.
    if (self === undefined || (kind !== 'inbox' && kind !== 'workload')) return false
    return query.isActive() || covers(query, { self })
  }

  /** 함께 연 다른 조회가 이어받는 위치보다 앞서 읽었으면 그 사이의 신호는 오지 않는다. */
  function catchUp({ project: followed, seq, self }: Followed) {
    const current = generation
    const work = client
      .getQueryCache()
      .findAll({ type: 'active', predicate: isLive })
      .flatMap((query) => {
        const [kind, , owner] = query.queryKey
        if (kind === 'rounds') {
          const need = { project: seq }
          return owner !== followed || seq === undefined || covers(query, need) ? [] : [reread(query, need)]
        }
        const need = { self }
        if (self === undefined || (kind !== 'inbox' && kind !== 'workload')) return []
        const settled = query.state.fetchStatus === 'idle' && query.state.status === 'success'
        return settled && !query.state.isInvalidated && covers(query, need) ? [] : [reread(query, need)]
      })
    void reachedAll(work).then((reached) => {
      if (!reached && current === generation) drop()
    })
  }

  function lastApplied() {
    const times = client
      .getQueryCache()
      .findAll({ type: 'active', predicate: isLive })
      .map((query) => query.state.dataUpdatedAt)
    return Math.max(0, ...times)
  }

  function schedule(now: boolean) {
    clearTimeout(reopening)
    if (paused || !onlineManager.isOnline()) return
    // 바로 여는 것은 간격의 차례에 넣지 않는다.
    const seconds = now ? 0 : reopenSeconds[Math.min(failures++, reopenSeconds.length - 1)]!
    reopening = setTimeout(connect, seconds * 1000)
  }

  function stopQuietTimer() {
    clearTimeout(quietTimer)
    quietTimer = undefined
  }

  function showDisconnect() {
    if (!state.quiet) return
    stopQuietTimer()
    publish({ quiet: false })
  }

  /** 지금 연결을 버리고 다시 연다. */
  function drop({ now = false, returning = false } = {}) {
    disconnect()
    const already = isLost()
    // 숨은 동안 처음 끊겼으면 복귀 전부터 띠를 감춘다. 한 번 보인 띠는 복구할 때까지 둔다.
    const announced = already && !state.quiet
    const quiet = !announced && !paused && (hidden || (returning && onlineManager.isOnline() && navigator.onLine))
    if (!quiet || hidden) stopQuietTimer()
    else {
      // 짧게 탭을 오가는 동안에는 기한을 연장하지 않는다.
      quietTimer ??= setTimeout(() => {
        if (hidden) stopQuietTimer()
        else showDisconnect()
      }, tabReturnGrace)
    }
    const lostAsOf = already ? state.lostAsOf : lastApplied()
    if (!already) lostAt = Date.now()
    phase = 'lost'
    publish({ lostAsOf, reconnecting: false, quiet })
    schedule(now)
  }

  function readFailed(query: Query, error: unknown) {
    if (!hidden) {
      // 다른 조회가 오래 걸려도 복귀 후 먼저 실패한 조회가 있으면 바로 알린다.
      if (isUnreachable(error) || error instanceof SessionErrorDuringEdit) showDisconnect()
      return
    }
    if (paused || !isUnreachable(error) || query.state.data === undefined) return
    if (isAccessBlockedQuery(client, query.queryKey)) return
    // 숨은 동안의 실패도 연결을 끊되, 다시 읽을 때까지 직전 값과 그 시각을 유지한다.
    if (phase !== 'lost') drop()
    if (state.quiet) query.setState({ status: 'success', error: null, isInvalidated: true })
  }

  /** 다시 연 뒤 열린 화면을 모두 읽는다. 읽기를 마쳐야 끊김을 거둔다. */
  async function resync() {
    const current = generation
    const since = Date.now()
    phase = 'resyncing'
    publish({ reconnecting: true })
    // 신호를 받는 조회는 연 뒤에 보낸 읽기로 채운다. 나머지는 끊긴 뒤 이미 새로 읽었으면 두 번 읽지 않는다.
    const reading = within(
      readLimit,
      Promise.all([
        client.invalidateQueries({ predicate: isLive }),
        client.invalidateQueries(
          {
            predicate: (query) =>
              !isLive(query) && (query.state.status === 'error' || query.state.dataUpdatedAt <= lostAt),
          },
          { cancelRefetch: false },
        ),
      ]),
    )
    const reached = await reading.then(
      () => true,
      () => false,
    )
    if (current !== generation) return
    const failed = client
      .getQueryCache()
      .findAll({ type: 'active' })
      .some(
        (query) =>
          query.state.error instanceof SessionErrorDuringEdit ||
          (failedToReach(query) && (query.state.errorUpdatedAt >= since || !query.state.errorUpdatedAt)),
      )
    if (!reached || failed) return drop()
    stopQuietTimer()
    phase = 'live'
    failures = 0
    fromHead = false
    publish({ reconnecting: false, quiet: false })
    pump()
  }

  /** 앞 읽기에서 간격이 지나는 시각이다. */
  const readableAt = (query: Query) =>
    Math.max(query.state.dataUpdatedAt, query.state.errorUpdatedAt) + (query.meta!.liveEvery as number)

  function arm(query: Query, entry: { need: Need; timer?: ReturnType<typeof setTimeout> }) {
    entry.timer = setTimeout(() => void readHeld(query, entry), Math.max(0, readableAt(query) - Date.now()))
  }

  /** 간격을 두고 읽는 조회는 다른 신호의 적용을 막지 않고 따로 읽는다. */
  function later(query: Query, need: Need) {
    const waiting = held.get(query.queryHash)
    if (waiting) {
      for (const scope of ['project', 'self'] as const) {
        if (need[scope] !== undefined) waiting.need[scope] = Math.max(waiting.need[scope] ?? 0, need[scope])
      }
      return
    }
    const entry = { need }
    held.set(query.queryHash, entry)
    arm(query, entry)
  }

  async function readHeld(query: Query, entry: { need: Need; timer?: ReturnType<typeof setTimeout> }) {
    const current = generation
    const joined = query.state.fetchStatus !== 'idle'
    if (!joined) {
      if (!query.isActive()) {
        held.delete(query.queryHash)
        return void client.invalidateQueries({ queryKey: query.queryKey, exact: true, refetchType: 'none' })
      }
      if (covers(query, entry.need)) return void held.delete(query.queryHash)
      // 그사이 다른 까닭으로 읽었으면 그때부터 간격을 다시 센다.
      if (Date.now() < readableAt(query)) return arm(query, entry)
      highlights.reading()
    }
    // 앞서 보낸 읽기에 얹혔으면 그 답은 신호보다 앞선 값일 수 있다.
    const asked = joined ? undefined : { ...entry.need }
    const reached = await reachedAll([refetch(query)])
    if (current !== generation) return
    if (!reached) return drop()
    if (!joined) {
      // 함께 적용한 다른 신호가 강조 시간을 먼저 닫았을 수 있다.
      highlights.reading()
      highlights.painting()
    }
    // 읽는 동안 온 신호가 남았으면 간격 뒤에 한 번 더 읽는다. 읽지 못했으면 다음 신호를 기다린다.
    const newer = !asked || entry.need.project !== asked.project || entry.need.self !== asked.self
    if (query.state.status === 'error' || !newer || covers(query, entry.need)) held.delete(query.queryHash)
    else arm(query, entry)
  }

  /** 신호가 가리키는 조회를 읽는다. 서버에 닿지 않았으면 false다. */
  async function apply(batch: Received[]) {
    const work = client
      .getQueryCache()
      .findAll({ predicate: isLive })
      .map(async (query) => {
        const need: Need = {}
        for (const received of batch) {
          const { scope, seq } = received.change
          if (matches(query, user, received, batch)) need[scope] = Math.max(need[scope] ?? 0, seq)
        }
        if (need.project === undefined && need.self === undefined) return true
        if (!query.isActive()) {
          await client.invalidateQueries({ queryKey: query.queryKey, exact: true, refetchType: 'none' })
          return true
        }
        if (query.isDisabled() || covers(query, need)) return true
        if (query.meta?.liveEvery) {
          later(query, need)
          return true
        }
        highlights.reading()
        return reread(query, need)
      })
    return reachedAll(work)
  }

  function pump() {
    if (pumping || phase !== 'live' || pending.length === 0) return
    pumping = true
    const current = generation
    const batch = pending.splice(0)
    void apply(batch).then((reached) => {
      if (current !== generation) return
      pumping = false
      highlights.painting()
      if (!reached) return drop()
      applied = batch.at(-1)!.cursor
      failures = 0
      pump()
    })
  }

  /** 구독하는 화면이 바뀌었다. 같은 범위면 연결을 둔다. */
  function reconcile() {
    if (!running || paused) return
    const follow = wanted()
    const next = follow?.project ?? null
    if (next === project) return
    if (follow && !follow.settled) {
      // 다른 프로젝트의 신호는 새 화면을 읽는 동안에도 받지 않는다.
      if (!project) return
      disconnect()
      project = undefined
      applied = null
      return
    }
    applied = null
    if (isLost()) {
      // 끊긴 채 화면을 옮겼다. 새 범위를 바로 열어 보고, 열리면 모두 다시 읽는다.
      phase = 'lost'
      project = next
      publish({ reconnecting: false })
      schedule(true)
      return
    }
    connect()
  }

  function visibility() {
    if (document.visibilityState === 'hidden') {
      hidden = true
      clearTimeout(silence)
      cancelWorkloadReads(client, user)
    } else if (hidden) {
      hidden = false
      drop({ now: true, returning: true })
    }
  }

  function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
  }

  /** 끊긴 채 기다리는 연결을 지금 연다. */
  function retry() {
    if (phase !== 'lost') return
    publish({ reconnecting: true })
    failures = 0
    schedule(true)
  }

  return {
    subscribe,
    retry,
    showDisconnect,
    state: () => state,
    start() {
      running = true
      hidden = document.visibilityState === 'hidden'
      document.addEventListener('visibilitychange', visibility)
      stopWatchingReads = client.getQueryCache().subscribe((event) => {
        if (event.type === 'updated' && event.action.type === 'error' && event.query.isActive())
          readFailed(event.query as Query, event.action.error)
      })
      stopWatching = onlineManager.subscribe((online) => {
        if (!online) drop()
        else if (phase === 'lost') schedule(true)
      })
      if (!onlineManager.isOnline()) drop()
      queueMicrotask(reconcile)
    },
    /** 세션이 끝난 동안 연결과 다시 열기를 멈춘다. */
    pause() {
      paused = true
      showDisconnect()
      disconnect()
    },
    /** 다시 로그인했다. 바로 다시 열고 열린 화면을 모두 읽는다. */
    resume() {
      paused = false
      if (running) drop({ now: true })
    },
    stop() {
      running = false
      stopQuietTimer()
      stopWatchingReads?.()
      disconnect()
      project = undefined
      phase = 'connecting'
      document.removeEventListener('visibilitychange', visibility)
      stopWatching?.()
    },
    follow(followed: Followed) {
      follows.add(followed)
      queueMicrotask(reconcile)
      return () => {
        follows.delete(followed)
        queueMicrotask(reconcile)
      }
    },
    /** 화면의 조회가 서버에 닿지 않았다. */
    unreachable() {
      if (!running || paused) return
      if (!isLost()) drop()
      else if (!hidden) showDisconnect()
    },
    mute: highlights.mute,
    takeFlash: highlights.takeFlash,
  }
}

export type LiveConnection = ReturnType<typeof createLiveConnection>
