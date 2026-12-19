import type { CSSProperties } from 'react'
import { Toaster as Sonner, type ToasterProps } from 'sonner'

const toastStyle: CSSProperties = {
  height: '52px',
  padding: '0 16px',
  border: '1px solid var(--border)',
  borderRadius: '10px',
  background: 'var(--popover)',
  color: 'var(--popover-foreground)',
  fontSize: '14px',
  lineHeight: '20px',
  boxShadow: 'none',
}

function Toaster({ ...props }: ToasterProps) {
  return (
    <Sonner
      theme="light"
      position="bottom-right"
      duration={8000}
      visibleToasts={1}
      offset={16}
      customAriaLabel="알림"
      style={{ '--width': '320px' } as CSSProperties}
      toastOptions={{
        style: toastStyle,
        classNames: { title: 'text-sm! leading-5! font-normal!' },
      }}
      {...props}
    />
  )
}

export { Toaster }
