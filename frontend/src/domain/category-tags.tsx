import { cn } from 'cn'
import { type ComponentProps, useLayoutEffect, useRef, useState } from 'react'

import { categoryLabel, sortCategories } from '@/domain/category'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/ui/tooltip'

const GAP = 4
// 한 줄 밖을 잘라도 초점 테두리가 보이도록 여백을 남긴다.
const RING = 3
const TAG =
  'h-[22px] min-w-0 max-w-full shrink border-border bg-transparent px-2 py-0.5 text-xs leading-4 font-medium text-foreground'
const MORE = 'px-[5px] tabular-nums'

function CategoryTag({
  name,
  className,
  ...props
}: { name: string; className?: string } & Omit<ComponentProps<typeof Badge>, 'children'>) {
  return (
    <Badge variant="outline" className={cn(TAG, className)} {...props}>
      <span className="min-w-0 truncate">{name}</span>
    </Badge>
  )
}

// 창이 열리는 동안 getBoundingClientRect는 축소된 폭을 돌려주므로 변환 전의 배치 폭을 잰다.
function layoutWidth(element: Element) {
  return parseFloat(getComputedStyle(element).width) || 0
}

function Tag({ name, truncated }: { name: string; truncated: boolean }) {
  const badge = (
    <CategoryTag
      name={name}
      tabIndex={truncated ? 0 : undefined}
      className="focus-visible:ring-ring/50 outline-none focus-visible:ring-3"
    />
  )
  if (!truncated) return badge
  return (
    <Tooltip>
      <TooltipTrigger asChild>{badge}</TooltipTrigger>
      <TooltipContent className="[overflow-wrap:anywhere]">{name}</TooltipContent>
    </Tooltip>
  )
}

export function CategoryTags({ categories }: { categories: readonly { id: string; name: string }[] }) {
  const names = sortCategories(categories).map((item) => ({ id: item.id, name: categoryLabel(item.name) }))
  const line = useRef<HTMLDivElement>(null)
  const sizes = useRef<HTMLDivElement>(null)
  const [fit, setFit] = useState<{ shown: number; truncated: boolean }>({ shown: names.length, truncated: false })
  const signature = names.map((item) => item.name).join('\n')
  // 측정용 +N은 가장 넓은 숫자 8을, 나올 수 있는 가장 긴 자릿수만큼 적는다.
  const widestMore = '+' + '8'.repeat(String(names.length - 1).length)

  useLayoutEffect(() => {
    const container = line.current
    if (!container) return
    function measure() {
      const width = Math.max(0, (container ? layoutWidth(container) : 0) - RING * 2)
      const items = [...(sizes.current?.children ?? [])].map(layoutWidth)
      const more = items.pop() ?? 0
      if (!width || !items.length) return
      let used = 0
      let shown = 0
      for (const [index, item] of items.entries()) {
        const next = used + (index ? GAP : 0) + item
        const rest = index < items.length - 1 ? GAP + more : 0
        if (next + rest > width) break
        used = next
        shown += 1
      }
      const truncated = shown === 0
      shown = Math.max(1, shown)
      setFit((previous) =>
        previous.shown === shown && previous.truncated === truncated ? previous : { shown, truncated },
      )
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(container)
    return () => observer.disconnect()
  }, [signature])

  if (!names.length) return <span className="text-muted-foreground">분류 없음</span>
  const hidden = names.length - Math.min(fit.shown, names.length)
  const all = names.map((item) => item.name).join(', ')
  return (
    <TooltipProvider>
      <div ref={line} className="relative -m-[3px] flex min-w-0 items-center gap-1 overflow-hidden p-[3px]">
        <div ref={sizes} aria-hidden="true" className="invisible absolute top-[3px] left-[3px] flex w-max">
          {names.map((item) => (
            <CategoryTag key={item.id} name={item.name} />
          ))}
          <Button type="button" variant="ghost" size="xs" tabIndex={-1} className={MORE}>
            {widestMore}
          </Button>
        </div>
        {names.slice(0, names.length - hidden).map((item) => (
          <Tag key={item.id} name={item.name} truncated={fit.truncated} />
        ))}
        {hidden > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="xs"
                aria-label={`분류 ${hidden}개 더 보기. 전체 분류: ${all}`}
                className={MORE}
              >
                +{hidden}
              </Button>
            </TooltipTrigger>
            <TooltipContent className="[overflow-wrap:anywhere]">{all}</TooltipContent>
          </Tooltip>
        )}
      </div>
    </TooltipProvider>
  )
}

export function CategoryBadges({ categories }: { categories: readonly { id: string; name: string }[] }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="text-sm leading-5 font-bold">분류</p>
      {categories.length === 0 ? (
        <p className="text-muted-foreground text-sm leading-5">분류 없음</p>
      ) : (
        <ul aria-label="분류" className="flex min-w-0 flex-wrap gap-1">
          {sortCategories(categories).map((item) => (
            <li key={item.id} className="max-w-full min-w-0">
              <Badge
                variant="outline"
                className={cn(TAG, 'h-auto min-h-[22px] [overflow-wrap:anywhere] whitespace-normal')}
              >
                {categoryLabel(item.name)}
              </Badge>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
