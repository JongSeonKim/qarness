import type { InboxItem } from '@/api/schema.gen'

export function ItemTarget({ item: { target, waitingCount = 1 } }: { item: InboxItem }) {
  const text = `${target.roundNo}회차 · ${target.tcKey} ${target.tcName}`
  return waitingCount > 1 ? (
    <>
      {text} <span className="whitespace-nowrap">외 {waitingCount - 1}건</span>
    </>
  ) : (
    <>
      {text} · <span className="whitespace-nowrap">#{target.attemptNo}</span>
    </>
  )
}
