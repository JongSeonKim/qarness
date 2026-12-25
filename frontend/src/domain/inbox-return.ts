// 받은 일에서 연 실행 상세가 돌아갈 곳이다. 방문 기록에만 담아, 새 탭이나 주소로 바로 연 상세에는 없다.
export interface InboxOrigin {
  tab?: 'snoozed' | 'done'
  item: string
  /** 그 항목이 가리키는 TC다. */
  tcKey: string
}

export function inboxLink({ tab, item }: InboxOrigin) {
  return { to: '/inbox', search: { tab, item }, resetScroll: false } as const
}
