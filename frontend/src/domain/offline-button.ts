const still = {
  default: 'aria-disabled:hover:bg-primary',
  outline: 'aria-disabled:hover:bg-background dark:aria-disabled:hover:bg-input/30',
  ghost: 'aria-disabled:hover:bg-transparent dark:aria-disabled:hover:bg-transparent',
  destructive: 'aria-disabled:hover:bg-destructive dark:aria-disabled:hover:bg-destructive/20',
}

export type OfflineButtonVariant = keyof typeof still

/**
 * 서버 연결이 끊긴 것만으로 막힌 버튼이다. hover에 반응하지 않는다.
 * 다른 사유로도 막힌 버튼에는 쓰지 않는다.
 */
export function offlineButtonStyle(variant: OfflineButtonVariant, noticeId: string, className = '') {
  return {
    'aria-disabled': true,
    'aria-describedby': noticeId,
    className: `cursor-default aria-disabled:opacity-50 aria-disabled:active:translate-y-0 ${still[variant]} ${className}`,
  }
}
