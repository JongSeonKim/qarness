// 새 탭이나 직접 연 상세에서 받은 일로 돌아가지 않도록 방문 기록에만 담는다.
export interface InboxOrigin {
  tab?: 'snoozed' | 'done'
  item: string
  tcKey: string
}

export function inboxLink({ tab, item }: InboxOrigin) {
  return { to: '/inbox', search: { tab, item }, resetScroll: false } as const
}
