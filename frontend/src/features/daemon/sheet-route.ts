// 프로바이더 상세와 프로필 편집이 함께 쓰는 시트의 주소와 닫기다. 주소의 검색 값이 열림 상태다.
import type { HistoryState } from '@tanstack/history'
import { useLocation, useNavigate, useRouter, useRouterState } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

declare module '@tanstack/react-router' {
  interface HistoryState {
    /** 목록에서 시트를 열며 쌓은 기록이다. 닫을 때 뒤로 간다. */
    sheet?: boolean
  }
}

export const sheetState: HistoryState = { sheet: true }

/** 시트 안의 끊김 안내 id다. 끊겨서 막은 저장과 전환이 이 안내를 가리킨다. */
export const sheetNoticeId = 'sheet-connection-notice'

/** 시트 위 확인 창 안의 끊김 안내 id다. */
export const confirmNoticeId = 'confirm-connection-notice'

/**
 * 목록에서 연 시트는 뒤로 가서 닫고, 주소로 바로 연 시트는 검색 값을 지운다. 저장하지 않은 편집이 있으면 두
 * 경우 모두 떠나기 확인이 먼저 뜬다. 머무르면 `stay`를 불러 다시 닫을 수 있게 한다.
 */
export function useSheetRoute(path: '/environment/providers' | '/environment/profiles') {
  const router = useRouter()
  const navigate = useNavigate()
  const pushed = useRouterState({ select: (state) => Boolean(state.location.state.sheet) })
  const href = useLocation({ select: (location) => location.href })
  const closing = useRef(false)
  useEffect(() => {
    closing.current = false
  }, [href])
  const close = (options?: { ignoreBlocker?: boolean }) => {
    // 뒤로 가기가 끝나기 전에 한 번 더 뒤로 가면 화면을 벗어난다.
    if (closing.current) return
    closing.current = true
    if (pushed) router.history.back(options)
    else void navigate({ to: path, search: {}, replace: true, resetScroll: false, ...options })
  }
  const stay = () => {
    closing.current = false
  }
  /** 열린 시트의 대상만 바꾼다. 닫는 방식은 그대로다. */
  const replace = (search: { profile: string }) => {
    void navigate({
      to: path,
      search,
      replace: true,
      resetScroll: false,
      ignoreBlocker: true,
      state: pushed ? sheetState : undefined,
    })
  }
  return { close, stay, replace }
}
