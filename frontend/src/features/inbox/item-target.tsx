import type { InboxItem } from '@/api/schema.gen'

/** 항목이 가리키는 대상 한 줄이다. 길면 줄을 바꾸되 끝의 건수나 시도 번호는 나누지 않는다. */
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
