import { onlineManager, QueryClient, type QueryKey, QueryObserver } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { createLiveConnection, type Followed, type LiveConnection } from '@/domain/live-connection'
import { returnToTab, streams } from '@/test/event-source'

const user = 'me'
const round = 'round-12'

beforeEach(() => {
  vi.useFakeTimers()
})

const running: { live: LiveConnection; client: QueryClient }[] = []
afterEach(() => {
  running.splice(0).forEach(({ live, client }) => {
    live.stop()
    client.clear()
  })
  onlineManager.setOnline(true)
  vi.useRealTimers()
})

const pass = (milliseconds = 0) => vi.advanceTimersByTimeAsync(milliseconds)

interface Value {
  projectSeq?: number
  selfSeq?: number
  roundId?: string
  cases?: { attempts: { runId: string }[] }[]
}

/** 화면이 띄운 조회 하나다. 서버가 지금 답하는 값과 읽은 횟수를 가진다. */
function screenQuery(client: QueryClient, queryKey: QueryKey, initial: Value = {}, liveEvery?: number) {
  const server = {
    value: initial,
    reads: 0,
    hold: null as Promise<void> | null,
    failing: false,
  }
  const read = async () => {
    server.reads += 1
    // 읽기를 시작한 때의 값을 답한다.
    const value = server.value
    await server.hold
    if (server.failing) throw new TypeError('unreachable')
    return value
  }
  const meta = liveEvery ? { liveEvery } : undefined
  const observer = new QueryObserver(client, { queryKey, queryFn: read, retry: false, meta })
  observer.subscribe(() => undefined)
  return Object.assign(server, {
    data: () => client.getQueryData<Value>(queryKey),
    result: () => observer.getCurrentResult(),
  })
}

/** 읽기의 답을 붙들어 둔다. */
function holdReads(query: { hold: Promise<void> | null }) {
  let release = () => undefined as void
  query.hold = new Promise<void>((resolve) => (release = resolve))
  return () => {
    query.hold = null
    release()
  }
}

async function connect(followed: Followed | null = { project: 'qa', cursor: 'start', seq: 0, settled: true }) {
  const client = new QueryClient()
  const live = createLiveConnection(client, user)
  running.push({ live, client })
  const detail = screenQuery(client, ['rounds', user, 'qa', 'detail', '12', undefined], {
    projectSeq: 0,
    roundId: round,
    cases: [{ attempts: [{ runId: 'run-1' }] }],
  })
  const environment = screenQuery(client, ['daemon-environment', user])
  await pass()
  const leave = followed ? live.follow(followed) : () => undefined
  live.start()
  await pass()
  for (const query of [detail, environment]) query.reads = 0
  return { client, live, detail, environment, leave }
}

let sequence = 0
function send(type: string, entityId: string, seq = ++sequence, projectId: string | null = 'qa') {
  sequence = seq
  const scope = projectId ? 'project' : 'self'
  streams.current()!.change({ scope, seq, type, entityId, ...(projectId ? { projectId } : {}) }, `cursor-${seq}`)
}

const address = () => Object.fromEntries(streams.current()!.url.searchParams)

test('신호가 가리키는 화면만 다시 읽고, 회차에 없는 Run의 신호는 건너뛴다', async () => {
  const { client, detail, environment } = await connect()
  const own = screenQuery(client, ['rounds', user, 'qa', 'run', round, 'run-1'])
  const other = screenQuery(client, ['rounds', user, 'qa', 'run', round, 'run-2'])
  const list = screenQuery(client, ['rounds', user, 'qa', 'list', ''])
  const elsewhere = screenQuery(client, ['rounds', user, 'qb', 'list', ''])
  await pass()
  const all = [detail, own, other, list, elsewhere, environment]
  const readsAfter = async (change: () => void) => {
    all.forEach((query) => (query.reads = 0))
    change()
    await pass(100)
    return all.map((query) => query.reads)
  }

  expect(await readsAfter(() => send('run.changed', 'run-9'))).toEqual([0, 0, 0, 1, 0, 0])
  expect(await readsAfter(() => send('run.changed', 'run-1'))).toEqual([1, 1, 0, 1, 0, 0])
  expect(await readsAfter(() => send('round.changed', round))).toEqual([1, 1, 1, 1, 0, 0])
  expect(await readsAfter(() => send('daemon.readiness_changed', user, 1, null))).toEqual([0, 0, 0, 0, 0, 1])
  expect(await readsAfter(() => send('inbox.changed', user, 2, null))).toEqual([0, 0, 0, 0, 0, 0])
})

test('한꺼번에 온 신호는 한 번만 읽고, 읽은 값이 반영한 순번의 신호는 건너뛴다', async () => {
  const { detail } = await connect()
  detail.value = { ...detail.value, projectSeq: 5 }

  for (const seq of [1, 2, 3]) send('run.changed', 'run-1', seq)
  await pass(100)
  expect(detail.reads).toBe(1)

  send('run.changed', 'run-1', 4)
  send('round.changed', round, 5)
  await pass(100)
  expect(detail.reads).toBe(1)
})

test('읽는 중에 온 신호는 그 답 뒤에 한 번 더 읽어 앞선 값이 남지 않는다', async () => {
  const { detail } = await connect()
  const release = holdReads(detail)
  detail.value = { ...detail.value, projectSeq: 1 }
  send('run.changed', 'run-1', 1)
  await pass(100)

  // 첫 읽기가 가는 사이 서버의 값이 다시 바뀐다.
  detail.value = { ...detail.value, projectSeq: 2 }
  send('run.changed', 'run-1', 2)
  await pass(100)
  expect(detail.reads).toBe(1)

  release()
  await pass(100)
  expect(detail.reads).toBe(2)
  expect(detail.data()?.projectSeq).toBe(2)
})

test('끊기면 마지막으로 적용한 위치에서 다시 열고, 모두 읽은 뒤에 끊김을 거둔다', async () => {
  const { live, detail, environment } = await connect()
  send('run.changed', 'run-1', 1)
  await pass(100)
  // 받기만 하고 적용하기 전에 끊긴다.
  send('run.changed', 'run-1', 2)
  detail.reads = 0

  streams.current()!.fail()
  expect(live.state().lost).toBe(true)
  const release = holdReads(detail)
  detail.value = { ...detail.value, projectSeq: 2 }
  await pass(1_000)
  await pass(10)
  expect(address()).toEqual({ projectId: 'qa', after: 'cursor-1' })
  expect(live.state()).toMatchObject({ lost: true, reconnecting: true })

  release()
  await pass()
  expect(live.state()).toMatchObject({ lost: false, reconnecting: false })
  expect(environment.reads).toBeGreaterThan(0)
  expect(detail.data()?.projectSeq).toBe(2)
})

test('서버가 위치를 받지 않으면 버리고 바로 새로 열어 다시 읽는다', async () => {
  const { live, detail } = await connect()

  streams.current()!.reset('expired')
  expect(live.state().lost).toBe(true)
  await pass(10)
  expect(address()).toEqual({ projectId: 'qa' })
  expect(live.state().lost).toBe(false)
  expect(detail.reads).toBeGreaterThan(0)
})

test('10초 동안 아무 신호도 없으면 끊긴 것으로 보고 다시 연다', async () => {
  const { live } = await connect()

  await pass(60_000)
  expect(live.state().lost).toBe(false)

  streams.heartbeat = false
  const source = streams.current()!
  await pass(15_000)
  expect(source.closed).toBe(true)
  expect(streams.current()).not.toBe(source)
})

test('숨었던 탭으로 돌아오면 닫고 새로 열어 다시 읽는다', async () => {
  const { live, detail } = await connect()
  const source = streams.current()!
  const visibility = vi.spyOn(document, 'visibilityState', 'get')

  visibility.mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  await pass(60_000)
  expect(source.closed).toBe(false)

  visibility.mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  expect(source.closed).toBe(true)
  expect(live.state()).toMatchObject({ lost: true, quiet: true })
  await pass(10)
  expect(live.state()).toMatchObject({ lost: false, quiet: false })
  expect(detail.reads).toBe(1)
  visibility.mockRestore()
})

test('숨은 동안 연결과 재시도가 실패해도 돌아올 때부터 3초를 센다', async () => {
  const { live } = await connect()
  const visibility = vi.spyOn(document, 'visibilityState', 'get')
  streams.autoOpen = false
  visibility.mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  streams.current()!.fail()
  await pass(1_000)
  streams.current()!.fail()
  await pass(4_000)
  // 복귀 첫 프레임에도 띠가 없어야 하므로 숨은 동안부터 표시하지 않는다.
  expect(live.state()).toMatchObject({ lost: true, quiet: true })
  visibility.mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  visibility.mockRestore()
  await pass(2_999)
  expect(live.state().quiet).toBe(true)
  await pass(1)
  expect(live.state()).toMatchObject({ lost: true, quiet: false })
})

test('숨은 동안 연결과 조회가 함께 실패해도 복귀 후 새 답이 올 때까지 읽어 둔 값을 보인다', async () => {
  const { detail } = await connect()
  const before = detail.data()
  const visibility = vi.spyOn(document, 'visibilityState', 'get')
  visibility.mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  detail.failing = true
  streams.autoOpen = false
  streams.current()!.fail()
  await pass(1_000)
  streams.current()!.fail()
  await pass()
  expect(detail.reads).toBeGreaterThan(0)

  detail.failing = false
  detail.value = { ...before, projectSeq: 1 }
  const release = holdReads(detail)
  streams.autoOpen = true
  visibility.mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  visibility.mockRestore()
  expect(detail.result()).toMatchObject({ data: before, isError: false })
  await pass(350)
  expect(detail.result()).toMatchObject({ data: before, isError: false, isFetching: true })
  release()
  await pass()
  expect(detail.data()?.projectSeq).toBe(1)
})

test('숨은 동안 연결이 다시 열리고 프로젝트 목록 조회만 실패해도 복귀 직후 직전 목록을 보인다', async () => {
  const { client } = await connect()
  const projects = screenQuery(client, ['projects', user])
  await pass()
  const before = projects.data()

  const visibility = vi.spyOn(document, 'visibilityState', 'get')
  visibility.mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  projects.failing = true
  streams.current()!.fail()
  await pass(1_010)

  projects.failing = false
  visibility.mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  visibility.mockRestore()
  expect(projects.reads).toBe(2)
  expect(projects.result().data).toBe(before)
  expect(projects.result().isError).toBe(false)
})

test('다시 숨었다 돌아와도 첫 복귀에서 3초가 되면 읽는 중인 연결을 알린다', async () => {
  const { live, detail } = await connect()
  const release = holdReads(detail)
  returnToTab()
  await pass(2_000)
  returnToTab()
  await pass(999)
  expect(live.state()).toMatchObject({ lost: true, quiet: true, reconnecting: true })
  await pass(1)
  expect(live.state()).toMatchObject({ lost: true, quiet: false, reconnecting: true })
  release()
  await pass()
  expect(live.state().lost).toBe(false)
})

test('빠른 복귀의 남은 시간이 다음 복귀의 안내를 앞당기지 않는다', async () => {
  const { live } = await connect()
  returnToTab()
  await pass(2_000)
  streams.autoOpen = false
  returnToTab()
  await pass(1_000)
  expect(live.state().quiet).toBe(true)
  streams.current()!.fail()
  expect(live.state()).toMatchObject({ lost: true, quiet: false })
  returnToTab()
  expect(live.state()).toMatchObject({ lost: true, quiet: false })
})

test('다른 조회가 끝나기 전에도 복귀 중 읽기가 실패하면 바로 알린다', async () => {
  const { live, detail, environment } = await connect()
  const release = holdReads(environment)
  detail.failing = true
  returnToTab()
  await pass(10)
  expect(live.state()).toMatchObject({ lost: true, quiet: false })
  release()
  await pass()
  expect(live.state().lost).toBe(true)
})

test('돌아온 순간 브라우저가 오프라인이면 offline 이벤트 전에도 바로 알린다', async () => {
  const { live } = await connect()
  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  returnToTab()
  online.mockRestore()
  expect(live.state()).toMatchObject({ lost: true, quiet: false })
})

test('복귀 중 브라우저가 오프라인이 되면 바로 알리고 다시 열지 않는다', async () => {
  const { live } = await connect()
  returnToTab()
  onlineManager.setOnline(false)
  expect(live.state()).toMatchObject({ lost: true, quiet: false })
  await pass(3_000)
  expect(streams.current()).toBeUndefined()
})

test('첫 조회 중에 신호를 받고 숨었다 돌아오면, 늦게 온 앞선 답 뒤에 다시 읽는다', async () => {
  const { client } = await connect()
  const queryKey = ['rounds', user, 'qa', 'run', round, 'run-1']
  const run = screenQuery(client, queryKey, { projectSeq: 0 })
  await pass()
  const release = holdReads(run)
  void client.resetQueries({ queryKey })
  await pass()
  const visibility = vi.spyOn(document, 'visibilityState', 'get')

  run.value = { projectSeq: 1 }
  send('run.changed', 'run-1', 1)
  visibility.mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  await pass(100)
  visibility.mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  await pass(10)
  release()
  await pass(100)
  expect(run.data()?.projectSeq).toBe(1)
  visibility.mockRestore()
})

test('프로젝트를 바꾸면 앞 연결을 닫아 앞 신호를 버리고, 새 화면의 위치에서 연다', async () => {
  const { live, detail, leave } = await connect()
  const before = streams.current()!
  send('run.changed', 'run-1', 7)

  leave()
  const unfollow = live.follow({ project: 'qb', settled: false })
  await pass(100)
  expect(before.closed).toBe(true)
  expect(streams.current()).toBeUndefined()
  expect(detail.reads).toBe(0)

  unfollow()
  live.follow({ project: 'qb', cursor: 'next', seq: 0, settled: true })
  await pass()
  expect(address()).toEqual({ projectId: 'qb', after: 'next' })
  expect(live.state().lost).toBe(false)
})

test('함께 읽던 조회가 이어받는 위치보다 앞선 값이면 열면서 한 번 더 읽는다', async () => {
  const { client, live, leave } = await connect(null)
  leave()
  const run = screenQuery(client, ['rounds', user, 'qa', 'run', round, 'run-1'], { projectSeq: 2 })
  const current = screenQuery(client, ['rounds', user, 'qa', 'list', ''], { projectSeq: 3 })
  await pass()
  run.reads = 0
  current.reads = 0

  live.follow({ project: 'qa', cursor: 'from-3', seq: 3, settled: true })
  await pass(10)
  expect([run.reads, current.reads]).toEqual([1, 0])
})

/** `selfSeq`까지 읽은 받은 일과 내 작업을 띄우고, 개인 순번 5까지 읽은 화면의 위치에서 연결을 연다. */
async function openWithPersonal(selfSeq: number, followed: Partial<Followed> = { self: 5 }) {
  const { client, live, leave, environment } = await connect(null)
  leave()
  const inbox = screenQuery(client, ['inbox', user, 'qa', 'summary'], { projectSeq: 3, selfSeq })
  const workload = screenQuery(client, ['workload', user, 'summary'], { selfSeq })
  await pass()
  const all = [inbox, workload, environment]
  all.forEach((query) => (query.reads = 0))
  const open = async () => {
    live.follow({ project: 'qa', cursor: 'from-3', seq: 3, settled: true, ...followed })
    await pass(10)
  }
  return { client, live, inbox, workload, environment, open, reads: () => all.map((query) => query.reads) }
}

test('이어받는 개인 순번까지 읽은 받은 일과 내 작업은 연결을 열 때 두고, 순번이 없는 조회는 다시 읽는다', async () => {
  const { open, reads, inbox } = await openWithPersonal(5)
  await open()
  expect(reads()).toEqual([0, 0, 1])

  // 이어받은 뒤의 신호는 빠짐없이 반영한다.
  inbox.value = { projectSeq: 3, selfSeq: 6 }
  send('inbox.changed', user, 6, null)
  await pass(100)
  expect(reads()).toEqual([1, 0, 1])
})

test.each([
  ['개인 순번이 이어받는 위치보다 앞서면', 4, { self: 5 }],
  ['화면이 개인 순번을 주지 않으면', 5, {}],
  ['이어받을 위치 없이 지금부터 받으면', 5, { cursor: undefined, seq: undefined }],
] as const)('%s 받은 일과 내 작업도 연결을 열 때 다시 읽는다', async (_, selfSeq, followed) => {
  const { open, reads } = await openWithPersonal(selfSeq, followed)
  await open()
  expect(reads()).toEqual([1, 1, 1])
})

test('읽는 중인 받은 일은 그 답이 이어받는 위치보다 앞설 때만 한 번 더 읽는다', async () => {
  for (const [answered, expected] of [
    [5, 1],
    [4, 2],
  ] as const) {
    const { client, inbox, open } = await openWithPersonal(4)
    const release = holdReads(inbox)
    inbox.value = { projectSeq: 3, selfSeq: answered }
    void client.refetchQueries({ queryKey: ['inbox', user] })
    await pass()
    await open()
    expect(inbox.reads).toBe(1)

    inbox.value = { projectSeq: 3, selfSeq: 5 }
    release()
    await pass(10)
    expect(inbox.reads).toBe(expected)
    expect(inbox.data()?.selfSeq).toBe(5)
  }
})

test('이어받는 위치를 따라잡는 받은 일의 읽기가 서버에 닿지 않으면 끊긴 것으로 본다', async () => {
  const { live, inbox, open } = await openWithPersonal(4)
  inbox.failing = true
  await open()
  expect(live.state().lost).toBe(true)
})

test('보이지 않는 내 작업은 이어받는 위치까지 읽지 않았을 때만 다시 읽을 것으로 표시한다', async () => {
  for (const [selfSeq, invalidated] of [
    [5, false],
    [4, true],
  ] as const) {
    const { client, open } = await openWithPersonal(5)
    const hiddenKey = ['workload', user, 'jobs']
    client.setQueryData(hiddenKey, { selfSeq })
    await open()
    expect(client.getQueryState(hiddenKey)?.isInvalidated).toBe(invalidated)
  }
})

test('강조는 신호로 읽은 값에만 하고, 본인이 바꾼 대상과 5초 안의 같은 칸은 하지 않는다', async () => {
  const { live, detail } = await connect()
  expect(live.takeFlash('status', ['run-1'])).toBe(false)

  const signalled = async (check: () => void) => {
    const release = holdReads(detail)
    send('run.changed', 'run-1')
    await pass(100)
    check()
    release()
    await pass(1_000)
  }

  await signalled(() => {
    expect(live.takeFlash('status', ['run-1'])).toBe(true)
    expect(live.takeFlash('status', ['run-1'])).toBe(false)
    expect(live.takeFlash('verdict', ['run-1'])).toBe(true)
  })
  await pass(5_000)
  const done = live.mute(['run-1'])
  await signalled(() => expect(live.takeFlash('status', ['tc-1', 'run-1'])).toBe(false))
  done()
  await pass(3_100)
  await signalled(() => expect(live.takeFlash('status', ['tc-1', 'run-1'])).toBe(true))

  // 다시 열어 읽은 값이다.
  await pass(5_000)
  streams.current()!.fail()
  await pass(1_100)
  expect(live.takeFlash('status', ['run-1'])).toBe(false)
})

test('회차를 다시 읽는 사이에 온 새 Run의 신호는 그 답 뒤에 다시 읽는다', async () => {
  const { detail } = await connect()
  const release = holdReads(detail)
  detail.value = { ...detail.value, projectSeq: 11 }
  send('round.changed', round, 11)
  await pass(100)

  detail.value = { ...detail.value, projectSeq: 12 }
  send('run.changed', 'run-new', 12)
  await pass(100)
  release()
  await pass(100)
  expect(detail.data()?.projectSeq).toBe(12)
})

test('회차 신호와 함께 온 새 Run의 신호는 먼저 보낸 읽기가 앞선 값이면 다시 읽는다', async () => {
  const { client, detail } = await connect()
  const release = holdReads(detail)
  detail.value = { ...detail.value, projectSeq: 11 }
  void client.refetchQueries({ queryKey: ['rounds', user, 'qa', 'detail'] })
  await pass()

  detail.value = { ...detail.value, projectSeq: 12 }
  send('round.changed', round, 11)
  send('run.changed', 'run-new', 12)
  await pass(100)
  release()
  await pass(100)
  expect(detail.data()?.projectSeq).toBe(12)
})

test('열면서 다시 읽은 조회가 서버에 닿지 않으면 끊긴 것으로 본다', async () => {
  const { client, live, leave } = await connect(null)
  leave()
  const run = screenQuery(client, ['rounds', user, 'qa', 'run', round, 'run-1'], { projectSeq: 2 })
  await pass()
  run.failing = true

  live.follow({ project: 'qa', cursor: 'from-3', seq: 3, settled: true })
  await pass(10)
  expect(live.state().lost).toBe(true)
})

test('앞 연결의 느린 읽기는 새 연결의 신호를 막지 않는다', async () => {
  const { client, live, detail, leave } = await connect()
  holdReads(detail)
  send('run.changed', 'run-1', 1)
  await pass(100)

  leave()
  const next = screenQuery(client, ['rounds', user, 'qb', 'list', ''], { projectSeq: 0 })
  await pass()
  live.follow({ project: 'qb', cursor: 'next', seq: 0, settled: true })
  await pass(10)
  next.reads = 0

  send('run.changed', 'run-2', 1, 'qb')
  await pass(100)
  expect(next.reads).toBe(1)
})

test('멈췄다 다시 시작해도 연결은 하나다', async () => {
  const { live, detail } = await connect()
  live.stop()
  live.start()
  await pass(10)
  expect(streams.all.filter((source) => !source.closed)).toHaveLength(1)
  detail.reads = 0

  send('run.changed', 'run-1', 1)
  await pass(100)
  expect(detail.reads).toBe(1)
})

test('새로 연 연결도 위치를 거절하면 간격을 두고 다시 연다', async () => {
  await connect()
  streams.autoOpen = false
  streams.current()!.reset('invalid_cursor')
  await pass(10)

  for (const seconds of [1, 2, 4]) {
    streams.current()!.reset('invalid_cursor')
    await pass(seconds * 1_000 - 100)
    expect(streams.current()).toBeUndefined()
    await pass(200)
    expect(streams.current()).toBeDefined()
  }
})

test('간격을 둔 조회는 신호를 모아 간격마다 한 번 읽고, 다른 조회의 적용을 막지 않는다', async () => {
  const { client, detail } = await connect()
  const runs = screenQuery(client, ['rounds', user, 'qa', 'case-runs'], { projectSeq: 0 }, 5_000)
  await pass()
  runs.reads = 0

  // 방금 읽었으므로 간격이 지나야 읽는다. 그동안 온 신호는 한 번에 담긴다.
  runs.value = { projectSeq: 2 }
  send('run.changed', 'run-1', 1)
  await pass(1_000)
  send('run.changed', 'run-1', 2)
  await pass(100)
  expect(detail.reads).toBe(2)
  expect(runs.reads).toBe(0)

  await pass(4_000)
  expect(runs.reads).toBe(1)

  // 읽은 값이 아직 신호보다 앞서도 새 신호가 없으면 다시 읽지 않는다.
  send('run.changed', 'run-1', 3)
  await pass(30_000)
  expect(runs.reads).toBe(2)

  // 간격이 지난 뒤의 신호는 바로 읽는다.
  runs.value = { projectSeq: 4 }
  send('run.changed', 'run-1', 4)
  await pass(100)
  expect(runs.reads).toBe(3)
})

test('간격을 둔 조회를 읽는 동안 온 신호는 간격 뒤에 한 번 더 읽는다', async () => {
  const { client } = await connect()
  const history = screenQuery(client, ['rounds', user, 'qa', 'case-history', 'tc'], { projectSeq: 0 }, 1_000)
  await pass(1_000)
  history.reads = 0

  const release = holdReads(history)
  history.value = { projectSeq: 1 }
  send('run.changed', 'run-1', 1)
  await pass(100)
  history.value = { projectSeq: 2 }
  send('run.changed', 'run-1', 2)
  await pass(100)
  release()
  await pass(100)
  expect(history.reads).toBe(1)

  await pass(1_000)
  expect(history.reads).toBe(2)
})

test('회차 신호와 검토 신호에는 최근 실행과 실행 이력을 읽지 않는다', async () => {
  const { client } = await connect()
  const runs = screenQuery(client, ['rounds', user, 'qa', 'case-runs'], { projectSeq: 0 }, 5_000)
  const history = screenQuery(client, ['rounds', user, 'qa', 'case-history', 'tc'], { projectSeq: 0 }, 1_000)
  await pass(5_000)
  runs.reads = 0
  history.reads = 0

  send('round.changed', round, 1)
  send('review.changed', 'run-1', 2)
  await pass(10_000)
  expect([runs.reads, history.reads]).toEqual([0, 0])
})
