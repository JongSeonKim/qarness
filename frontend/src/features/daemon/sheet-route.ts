import type { HistoryState } from '@tanstack/history'
import { useLocation, useNavigate, useRouter, useRouterState } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

declare module '@tanstack/react-router' {
  interface HistoryState {
    sheet?: boolean
  }
}

export const sheetState: HistoryState = { sheet: true }

export const sheetNoticeId = 'sheet-connection-notice'

export const confirmNoticeId = 'confirm-connection-notice'

// 주소로 바로 열었을 때 뒤로 가면 목록을 벗어난다. 이동을 취소하면 다음 닫기를 위해 잠금을 풀어야 한다.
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
