// 서버는 제목과 설명을 보내지 않는다. 종류와 끝난 사유로 고른다.
import type { InboxItem } from '@/api/schema.gen'
import { neverStartedCauses } from '@/domain/attempt-state'

export function itemTitle({ kind, abortCause }: InboxItem) {
  if (kind === 'wait_stalled') return 'PC 연결을 기다리고 있습니다'
  if (abortCause && neverStartedCauses.has(abortCause)) return '실행을 시작하지 못했습니다'
  if (abortCause === 'output_invalid' || abortCause === 'outcome_unknown') return '실행이 판정 없이 끝났습니다'
  return '실행이 중단됐습니다'
}

export function itemSentence({ kind, tab }: InboxItem) {
  if (tab === 'done') return '처리가 끝난 항목입니다.'
  if (kind === 'wait_stalled')
    return 'PC를 켜고 연결하세요. 연결되면 이 항목은 사라지고, 차례가 되면 실행을 시작합니다.'
  return '실행 상세에서 이유를 확인하고 다시 실행하세요. 다시 실행하지 않으려면 「완료」를 누르세요.'
}
