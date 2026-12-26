import type { KeyboardEvent, MouseEvent } from 'react'

import { connectionNoticeId, focusConnectionNotice } from './environment-context'

const still = {
  default: 'aria-disabled:hover:bg-primary',
  outline: 'aria-disabled:hover:bg-background dark:aria-disabled:hover:bg-input/30',
  ghost: 'aria-disabled:hover:bg-transparent dark:aria-disabled:hover:bg-transparent',
  destructive: 'aria-disabled:hover:bg-destructive dark:aria-disabled:hover:bg-destructive/20',
}

/**
 * 서버 연결이 끊긴 것만으로 막힌 버튼이다. hover에 반응하지 않고, 누르면 끊김 띠로 초점이 간다.
 * 다른 사유로도 막힌 버튼에는 쓰지 않는다.
 */
export function offlineButton(variant: keyof typeof still = 'default', noticeId = connectionNoticeId, className = '') {
  return {
    'aria-disabled': true,
    'aria-describedby': noticeId,
    className: `cursor-default aria-disabled:opacity-50 aria-disabled:active:translate-y-0 ${still[variant]} ${className}`,
    onClick: (event: MouseEvent) => {
      // 버튼 모양의 링크도 옮겨 가지 않는다.
      event.preventDefault()
      focusConnectionNotice(noticeId)
    },
  }
}

/** href를 빼서 새 탭으로도 열 수 없게 하고, Tab과 Enter로 안내에 닿게 한다. */
export function offlineLink(noticeId: string | undefined) {
  if (!noticeId) return undefined
  return {
    disabled: true,
    tabIndex: 0,
    'aria-describedby': noticeId,
    onClick: () => focusConnectionNotice(noticeId),
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key !== 'Enter') return
      event.preventDefault()
      focusConnectionNotice(noticeId)
    },
  }
}
