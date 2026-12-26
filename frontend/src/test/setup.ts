import { configure } from '@testing-library/react'
import { afterEach } from 'vitest'

import { FakeEventSource, streams } from './event-source'

// 전체 시험을 함께 돌리면 화면 하나를 그리는 데 기본값 1초를 넘기기도 한다. 시험 제한 시간(5초)보다는 짧게 둔다.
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
  // jsdom에는 모달이 없다. 아래 화면의 비활성과 초점은 실제 브라우저에서 확인한다.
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
// 화면을 내린 뒤에도 남은 연결과 설정은 다음 시험에 넘기지 않는다.
afterEach(() => streams.reset())
