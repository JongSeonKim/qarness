import { DismissableLayer } from 'radix-ui/internal'
import { type CSSProperties, useEffect, useState } from 'react'
import { Toaster as Sonner, type ToasterProps } from 'sonner'

const width = 320
const gap = 8

const openWindows = '[data-slot="dialog-content"][data-state="open"], [data-slot="sheet-content"][data-state="open"]'
/** 토스트가 가리면 안 되는 창의 제목과 닫기 버튼이다. */
const windowHeads = '[data-slot="dialog-title"], [data-slot="sheet-title"], button[aria-label*="닫기"]'

/** 토스트가 열린 창의 제목이나 닫기 버튼과 겹치면 그 아래로 내린 위쪽 거리다. */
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

function useToastTop() {
  const [top, setTop] = useState(gap)
  useEffect(() => {
    function measure() {
      const toast = document.querySelector<HTMLElement>('[data-sonner-toast]:not([data-removed="true"])')
      if (toast) setTop(clearOfWindows(toast.offsetHeight))
    }
    const observer = new MutationObserver(measure)
    observer.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['data-state', 'data-mounted'],
    })
    // 창이 열리는 동안의 확대·이동이 끝난 자리로 다시 잰다.
    document.addEventListener('animationend', measure)
    window.addEventListener('resize', measure)
    return () => {
      observer.disconnect()
      document.removeEventListener('animationend', measure)
      window.removeEventListener('resize', measure)
    }
  }, [])
  return top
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
  return (
    // 창 위에 뜬 토스트를 눌러도 창 바깥을 누른 것으로 보지 않는다.
    <DismissableLayer.Branch className="contents">
      <Sonner
        theme="light"
        position="top-center"
        duration={8000}
        visibleToasts={1}
        offset={{ top }}
        mobileOffset={{ top, left: 0, right: 0 }}
        customAriaLabel="알림"
        style={toasterStyle}
        toastOptions={{
          style: toastStyle,
          classNames: {
            // 여백은 테두리 1px을 뺀 값이다.
            toast: 'py-[13px]! px-[15px]! has-[>button,>a]:py-[7px]! has-[>button,>a]:pr-[7px]!',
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
