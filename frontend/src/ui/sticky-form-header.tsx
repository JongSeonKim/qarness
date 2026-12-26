import { cn } from 'cn'
import { type ComponentPropsWithoutRef, useRef } from 'react'

import { useMainStickyHeading } from './main-scroll'

export function StickyFormHeader({ className, ...props }: ComponentPropsWithoutRef<'header'>) {
  const ref = useRef<HTMLElement>(null)
  useMainStickyHeading(ref)
  // main의 위·옆 여백까지 채워 스크롤되는 본문을 가린다.
  return (
    <header
      ref={ref}
      className={cn('bg-background sticky -top-6 z-10 -mx-6 min-w-0 border-b px-6', className)}
      {...props}
    />
  )
}
