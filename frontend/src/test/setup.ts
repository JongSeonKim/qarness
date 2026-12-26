import { configure } from '@testing-library/react'
import { afterEach } from 'vitest'

import { FakeEventSource, streams } from './event-source'

// 여러 시험이 함께 돌면 렌더링에 기본 대기 시간인 1초 이상 걸릴 수 있다.
configure({ asyncUtilTimeout: 3000 })

type MediaListener = (event: MediaQueryListEvent) => void

interface QueryState {
  matches: boolean
  listeners: Set<MediaListener>
}

let viewportWidth = 1024
const queries = new Map<string, QueryState>()

function evaluateMediaQuery(query: string) {
  const lessThan = /^\(width\s*<\s*([\d.]+)px\)$/.exec(query)
  return lessThan ? viewportWidth < Number(lessThan[1]) : false
}

function mediaStateFor(query: string) {
  let state = queries.get(query)
  if (!state) {
    state = { matches: evaluateMediaQuery(query), listeners: new Set() }
    queries.set(query, state)
  }
  return state
}

export function setViewportWidth(width: number) {
  viewportWidth = width
  for (const [query, state] of queries) {
    const matches = evaluateMediaQuery(query)
    if (matches === state.matches) continue
    state.matches = matches
    const event = { matches, media: query } as MediaQueryListEvent
    for (const listener of [...state.listeners]) listener(event)
  }
}

function installMatchMedia() {
  viewportWidth = 1024
  queries.clear()
  window.matchMedia = (query: string): MediaQueryList => {
    const state = mediaStateFor(query)
    return {
      get matches() {
        return state.matches
      },
      media: query,
      onchange: null,
      addEventListener: (type: string, listener: EventListenerOrEventListenerObject) => {
        if (type === 'change' && typeof listener === 'function') state.listeners.add(listener)
      },
      removeEventListener: (type: string, listener: EventListenerOrEventListenerObject) => {
        if (type === 'change' && typeof listener === 'function') state.listeners.delete(listener)
      },
      addListener: (listener: MediaListener) => {
        state.listeners.add(listener)
      },
      removeListener: (listener: MediaListener) => {
        state.listeners.delete(listener)
      },
      dispatchEvent: (event: Event) => {
        if (event.type === 'change') {
          for (const listener of [...state.listeners]) listener(event as MediaQueryListEvent)
        }
        return true
      },
    }
  }
}

installMatchMedia()

if (!Element.prototype.hasPointerCapture) {
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.setPointerCapture = () => undefined
  Element.prototype.releasePointerCapture = () => undefined
}

if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => undefined
}

if (!Element.prototype.scrollTo) {
  Element.prototype.scrollTo = function scrollTo(options?: ScrollToOptions | number, y?: number) {
    if (typeof options === 'number') {
      this.scrollLeft = options
      this.scrollTop = y ?? this.scrollTop
      return
    }
    if (options?.left !== undefined) this.scrollLeft = options.left
    if (options?.top !== undefined) this.scrollTop = options.top
  }
}

if (!('showModal' in HTMLDialogElement.prototype)) {
  // jsdom의 모달 대역은 아래 화면의 비활성화와 실제 브라우저의 초점 이동을 재현하지 못한다.
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) {
      this.open = true
    },
    close(this: HTMLDialogElement) {
      this.open = false
    },
  })
}

if (!globalThis.ResizeObserver) {
  globalThis.ResizeObserver = class ResizeObserver {
    // jsdom에는 레이아웃 관측이 없다.
    // eslint-disable-next-line @typescript-eslint/no-empty-function
    observe() {}
    // eslint-disable-next-line @typescript-eslint/no-empty-function
    unobserve() {}
    // eslint-disable-next-line @typescript-eslint/no-empty-function
    disconnect() {}
  }
}

window.EventSource = FakeEventSource as unknown as typeof EventSource
afterEach(() => streams.reset())
