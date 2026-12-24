import { useEffect, useState } from 'react'

// 연결 해제 창을 연 채 세션이 끝난 계정이다. 메모리에만 두어 새로 고침, 방문 기록, 복제한 탭에는 남지 않는다.
let interrupted: string | null = null

export function noteInterruptedDisconnect(userId: string) {
  interrupted = userId
}

/** 로그인하고 돌아온 실행 환경 화면이 한 번 읽고 지운다. 다른 계정으로 들어와도 지운다. */
export function useInterruptedDisconnect(userId: string) {
  const [returned, setReturned] = useState(() => interrupted === userId)
  useEffect(() => {
    interrupted = null
  }, [])
  return { returned, dismiss: () => setReturned(false) }
}
