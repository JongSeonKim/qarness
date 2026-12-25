// jsdom에 없는 EventSource의 대역이다. 시험이 여는 시점, 신호, 끊김을 정한다.
import { act } from '@testing-library/react'
import { vi } from 'vitest'

type Listener = (event: Event) => void

export const streamPosition = { cursor: 'cursor', projectSeq: 0, selfSeq: 0 }

export const streams = {
  all: [] as FakeEventSource[],
  /** 만들면 곧 열린다. 끄면 시험이 `open`을 부른다. */
  autoOpen: true,
  /** 열린 연결은 서버처럼 5초마다 신호를 보낸다. 무신호를 볼 때 끈다. */
  heartbeat: true,
  /** 지금 열려 있거나 여는 중인 연결이다. */
  current() {
    return this.all.findLast((source) => !source.closed)
  },
  reset() {
    this.all.forEach((source) => source.close())
    this.all = []
    this.autoOpen = true
    this.heartbeat = true
  },
}

export class FakeEventSource {
  readonly url: URL
  opened = false
  closed = false
  private listeners = new Map<string, Listener[]>()
  private beat?: ReturnType<typeof setInterval>

  constructor(url: string) {
    this.url = new URL(url, window.location.origin)
    streams.all.push(this)
    if (!streams.autoOpen) return
    // 처음 연결은 바로 열고, 다시 여는 연결은 실제처럼 화면이 다시 그려진 뒤에 연다.
    if (streams.all.length === 1) queueMicrotask(() => this.open())
    else setTimeout(() => this.open(), 5)
  }

  addEventListener(type: string, listener: Listener) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener])
  }

  close() {
    this.closed = true
    clearInterval(this.beat)
  }

  private emit(type: string, data?: object, lastEventId = '') {
    if (this.closed) return
    const event =
      data === undefined ? new Event(type) : new MessageEvent(type, { data: JSON.stringify(data), lastEventId })
    this.listeners.get(type)?.forEach((listener) => listener(event))
  }

  open() {
    if (this.closed) return
    if (streams.heartbeat) {
      this.beat = setInterval(() => streams.heartbeat && this.emit('heartbeat', {}), 5_000)
    }
    this.opened = true
    this.emit('open')
  }

  change(data: object, cursor: string) {
    this.emit('change', data, cursor)
  }

  reset(reason: string) {
    this.emit('reset', { reason })
  }

  fail() {
    this.emit('error')
  }
}

let sequence = 0

/** 열린 연결로 변경 신호 하나를 보낸다. `projectId`가 없으면 개인 신호다. */
export function signal(
  change: { type: string; entityId: string; projectId?: string; impact?: string; version?: number },
  seq?: number,
) {
  sequence = seq ?? sequence + 1
  const source = streams.current()
  if (!source) throw new Error('열린 신호 연결이 없습니다.')
  const scope = change.projectId ? 'project' : 'self'
  act(() =>
    source.change(
      { scope, seq: sequence, version: 1, recordedAt: '2026-12-25T00:00:00Z', ...change },
      `cursor-${sequence}`,
    ),
  )
}

export const roundChanged = (projectId: string, roundId: string) =>
  signal({ type: 'round.changed', entityId: roundId, projectId })

export const environmentChanged = (userId: string) => signal({ type: 'daemon.readiness_changed', entityId: userId })

/** 숨었던 탭으로 돌아온다. 신호 연결을 새로 열고 열린 화면을 다시 읽는다. */
export function returnToTab() {
  const visibility = vi.spyOn(document, 'visibilityState', 'get')
  for (const state of ['hidden', 'visible'] as const) {
    visibility.mockReturnValue(state)
    act(() => void document.dispatchEvent(new Event('visibilitychange', { bubbles: true })))
  }
  visibility.mockRestore()
}
