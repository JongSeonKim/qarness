// 회차 화면 안에서 실행 상세를 여닫는 주소다. 회차 ID를 담은 방문 기록 상태와 스크롤은 그대로 둔다.
import type { HistoryState } from '@tanstack/react-router'

export type RunTab = 'steps' | 'evidence' | 'environment'

export const runTabs: { id: RunTab; label: string }[] = [
  { id: 'steps', label: '단계' },
  { id: 'evidence', label: '증거' },
  { id: 'environment', label: '환경' },
]

/** 받은 일에서 연 TC의 상세를 벗어나면 받은 일로 돌아가는 길을 잊는다. */
const stay = (tcKey?: string) => ({
  state: (previous: HistoryState) =>
    previous.fromInbox && previous.fromInbox.tcKey !== tcKey ? { ...previous, fromInbox: undefined } : previous,
  resetScroll: false,
})

/** 프로젝트·검색 같은 나머지 주소 값은 그대로 둔다. */
const withTab =
  (tab: RunTab | undefined) =>
  <T extends object>(previous: T) => ({ ...previous, tab })

/** 탭을 주지 않으면 첫 탭(단계)이다. */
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
export function isRunCaseClick(target: Element, link?: HTMLAnchorElement | null) {
  const control = target.closest('a, button, input, label')
  return (!control || control === link) && !window.getSelection()?.toString()
}
