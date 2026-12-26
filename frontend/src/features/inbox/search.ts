import type { ListedTab } from '@/api/schema.gen'

export type InboxTab = Exclude<ListedTab, 'summary'>

export const tabLabels: Record<InboxTab, string> = { inbox: '받은 일', snoozed: '미룬 일', done: '완료' }

export function inboxSearch(input: Record<string, unknown>): { tab?: 'snoozed' | 'done'; item?: string } {
  return {
    tab: input.tab === 'snoozed' || input.tab === 'done' ? input.tab : undefined,
    item: typeof input.item === 'string' && input.item ? input.item : undefined,
  }
}
