import { X } from 'lucide-react'
import { type RefObject, useState } from 'react'

import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'

import { forgetPreviousPc, readPreviousPc } from './previous-pc'

/** 이전 PC를 끄라는 안내다. 닫을 때까지 남고, 닫으면 초점을 화면 제목으로 옮긴다. */
export function PreviousPcNotice({ userId, title }: { userId: string; title: RefObject<HTMLHeadingElement | null> }) {
  const [name, setName] = useState(() => readPreviousPc(userId))
  if (!name) return null

  function close() {
    forgetPreviousPc(userId)
    setName(null)
    title.current?.focus()
  }

  return (
    <Alert variant="warning" className="grid-cols-[minmax(0,1fr)_auto] items-start gap-2">
      <p className="[overflow-wrap:anywhere]">
        <strong className="font-semibold">이전 PC({name})를 끄세요.</strong> 연결은 끊겼지만 실행하던 작업이 계속 돌 수
        있습니다.
      </p>
      <Button type="button" variant="ghost" size="icon-xs" aria-label="이전 PC 안내 닫기" onClick={close}>
        <X aria-hidden="true" />
      </Button>
    </Alert>
  )
}
