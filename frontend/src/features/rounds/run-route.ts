import type { HistoryState } from '@tanstack/react-router'

export type RunTab = 'steps' | 'evidence' | 'environment'

export const runTabs: { id: RunTab; label: string }[] = [
  { id: 'steps', label: '단계' },
  { id: 'evidence', label: '증거' },
  { id: 'environment', label: '환경' },
]

const stay = (tcKey?: string) => ({
  state: (previous: HistoryState) =>
    previous.fromInbox && previous.fromInbox.tcKey !== tcKey ? { ...previous, fromInbox: undefined } : previous,
  resetScroll: false,
})

const withTab =
  (tab: RunTab | undefined) =>
  <T extends object>(previous: T) => ({ ...previous, tab })

export function runLink(no: number, tcKey: string, attemptNo: number, tab?: RunTab) {
  return {
    ...stay(tcKey),
    to: '/rounds/$no/runs/$tc/$attempt',
    params: { no: String(no), tc: tcKey, attempt: String(attemptNo) },
    search: withTab(tab === 'steps' ? undefined : tab),
  } as const
}

export function roundLink(no: number) {
  return { ...stay(), to: '/rounds/$no', params: { no: String(no) }, search: withTab(undefined) } as const
}

/** 다른 컨트롤은 제 동작을 하고, 글자를 끌어 고른 것은 누른 것이 아니다. */
export function isRunCaseClick(target: Element) {
  return !target.closest('a, button, input, label') && !window.getSelection()?.toString()
}
