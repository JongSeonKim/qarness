import { X } from 'lucide-react'
import { DismissableLayer } from 'radix-ui/internal'
import { type CSSProperties, type MouseEvent, useEffect, useRef, useState } from 'react'
import { Toaster as Sonner, type ToasterProps, useSonner } from 'sonner'

import { openWindows, returnFocus } from './return-focus'

const width = 320
const gap = 8

const windowHeads = '[data-slot="dialog-title"], [data-slot="sheet-title"], button[aria-label*="닫기"]'

function clearOfWindows(height: number) {
  const left = (document.documentElement.clientWidth - width) / 2
  const heads = Array.from(document.querySelectorAll(openWindows), (opened) =>
    Array.from(opened.querySelectorAll(windowHeads), (head) => head.getBoundingClientRect())
      // 낭독기용으로만 둔 제목은 자리를 차지하지 않는다.
      .filter((rect) => rect.width > 1 && rect.height > 1),
  ).sort((one, other) => (one[0]?.top ?? 0) - (other[0]?.top ?? 0))
  let top = gap
  for (const rects of heads) {
    const covered = rects.some(
      (rect) => rect.left < left + width && rect.right > left && rect.top < top + height && rect.bottom > top,
    )
    if (covered) top = Math.max(...rects.map((rect) => rect.bottom)) + gap
  }
  return top
}

const windowContents = '[data-slot="dialog-content"], [data-slot="sheet-content"]'

function useToastTop() {
  const [top, setTop] = useState(gap)
  const { toasts } = useSonner()
  useEffect(() => {
    if (!toasts.length) return
    function measure() {
      const toast = document.querySelector<HTMLElement>('[data-sonner-toast]:not([data-removed="true"])')
      if (toast) setTop(clearOfWindows(toast.offsetHeight))
    }
    // 창이 열리는 동안에는 크기와 위치가 변하므로 애니메이션이 끝난 뒤 다시 잰다.
    function settle(event: Event) {
      if (event.target instanceof Element && event.target.matches(windowContents)) measure()
    }
    // 토스트가 그려지기 전에는 높이를 잴 수 없다.
    const frame = requestAnimationFrame(measure)
    // 창과 배경이 body 바로 아래에 붙으므로 하위 트리 전체를 관찰할 필요가 없다.
    const observer = new MutationObserver(measure)
    observer.observe(document.body, { childList: true })
    document.addEventListener('animationend', settle)
    window.addEventListener('resize', measure)
    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      document.removeEventListener('animationend', settle)
      window.removeEventListener('resize', measure)
    }
  }, [toasts])
  return top
}

const toaster = '[data-sonner-toaster]'

function useFocusReturn() {
  // 토스트가 바뀌어도 남도록 토스트 밖에서 마지막으로 초점을 받은 것을 기억한다.
  const before = useRef<HTMLElement>(null)
  useEffect(() => {
    function remember({ target }: FocusEvent) {
      if (target instanceof HTMLElement && !target.closest(toaster)) before.current = target
    }
    document.addEventListener('focusin', remember)
    return () => document.removeEventListener('focusin', remember)
  }, [])
  return ({ target }: MouseEvent) => {
    if (!(target instanceof Element) || !target.closest('[data-close-button]')) return
    const focused = document.activeElement
    if (!(focused instanceof HTMLElement) || !focused.closest(toaster)) return
    // sonner는 초점이 나가면 스스로 기억한 자리로 옮긴다. 먼저 내보낸 뒤 옮긴다.
    focused.blur()
    returnFocus(before.current)
  }
}

const toasterStyle = {
  '--width': `${width}px`,
  // 600px 이하에서 sonner가 바꾸는 폭과 좌우 자리를 넓은 화면과 같게 둔다.
  width: `${width}px`,
  left: '50%',
  right: 'auto',
  transform: 'translateX(-50%)',
  // 창이 열리면 body가 누름을 막는다.
  pointerEvents: 'auto',
} as CSSProperties

const toastStyle: CSSProperties = {
  minHeight: '48px',
  gap: '16px',
  border: '1px solid var(--border)',
  borderRadius: 'var(--radius-lg)',
  background: 'var(--popover)',
  color: 'var(--popover-foreground)',
  fontSize: '14px',
  lineHeight: '20px',
  textAlign: 'left',
  boxShadow: '0 4px 12px rgb(0 0 0 / 10%)',
}

function Toaster({ ...props }: ToasterProps) {
  const top = useToastTop()
  const closing = useFocusReturn()
  return (
    // 창 위에 뜬 토스트를 눌러도 창 바깥을 누른 것으로 보지 않는다.
    <DismissableLayer.Branch className="contents" onClickCapture={closing}>
      <Sonner
        theme="light"
        position="top-center"
        duration={8000}
        visibleToasts={1}
        offset={{ top }}
        mobileOffset={{ top, left: 0, right: 0 }}
        customAriaLabel="알림"
        closeButton
        icons={{ close: <X aria-hidden="true" className="size-4" /> }}
        style={toasterStyle}
        toastOptions={{
          style: toastStyle,
          closeButtonAriaLabel: '닫기',
          classNames: {
            toast:
              'py-[7px]! pl-[15px]! pr-[7px]! [&>:is(button,a):not([data-close-button])]:-mr-2 [&>[data-icon-action]]:-mr-1!',
            closeButton:
              'static! order-last size-8! shrink-0 transform-none! rounded-md! border-0! bg-transparent! text-muted-foreground! hover:bg-accent! hover:text-foreground! focus-visible:shadow-none!',
            content: 'min-w-0 flex-1',
            title: 'text-sm! leading-5! font-normal!',
          },
        }}
        {...props}
      />
    </DismissableLayer.Branch>
  )
}

export { Toaster }
