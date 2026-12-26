// jsdom에는 EventSource가 없어 연결과 신호 순서를 시험에서 제어한다.
import { act } from '@testing-library/react'
import { vi } from 'vitest'

type Listener = (event: Event) => void

export const streamPosition = { cursor: 'cursor', projectSeq: 0, selfSeq: 0 }

export const streams = {
  all: [] as FakeEventSource[],
  autoOpen: true,
  heartbeat: true,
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

export function returnToTab() {
  const visibility = vi.spyOn(document, 'visibilityState', 'get')
  for (const state of ['hidden', 'visible'] as const) {
    visibility.mockReturnValue(state)
    act(() => void document.dispatchEvent(new Event('visibilitychange', { bubbles: true })))
  }
  visibility.mockRestore()
}
