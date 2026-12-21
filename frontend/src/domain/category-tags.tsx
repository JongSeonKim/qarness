import { cn } from 'cn'
import { useLayoutEffect, useRef, useState } from 'react'

import { categoryLabel, sortCategories } from '@/domain/category'
import { Badge } from '@/ui/badge'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/ui/tooltip'

const GAP = 4
/** 한 줄 밖을 자르면서도 3px 초점 테두리는 남기는 여백. 같은 크기의 음수 여백으로 자리는 그대로 둔다. */
const RING = 3

function Tag({ name, truncated }: { name: string; truncated: boolean }) {
  const badge = (
    <Badge
      variant="outline"
      tabIndex={truncated ? 0 : undefined}
      className="focus-visible:ring-ring/50 min-w-0 shrink outline-none focus-visible:ring-3"
    >
      <span className="min-w-0 truncate">{name}</span>
    </Badge>
  )
  if (!truncated) return badge
  return (
    <Tooltip>
      <TooltipTrigger asChild>{badge}</TooltipTrigger>
      <TooltipContent className="[overflow-wrap:anywhere]">{name}</TooltipContent>
    </Tooltip>
  )
}

/** 목록 칸 한 줄에 들어가는 만큼만 분류를 보이고, 나머지는 +N과 전체 이름 툴팁으로 알린다. */
export function CategoryTags({ categories }: { categories: readonly { id: string; name: string }[] }) {
  const names = sortCategories(categories).map((item) => ({ id: item.id, name: categoryLabel(item.name) }))
  const line = useRef<HTMLDivElement>(null)
  const sizes = useRef<HTMLDivElement>(null)
  const [fit, setFit] = useState<{ shown: number; truncated: boolean }>({ shown: names.length, truncated: false })
  const signature = names.map((item) => item.name).join('\n')

  useLayoutEffect(() => {
    const container = line.current
    if (!container) return
    function measure() {
      const width = Math.max(0, (container?.clientWidth ?? 0) - RING * 2)
      const items = [...(sizes.current?.children ?? [])].map((child) => child.getBoundingClientRect().width)
      const more = items.pop() ?? 0
      // 폭을 잴 수 없는 곳에서는 모두 보인다.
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
            <Badge key={item.id} variant="outline">
              {item.name}
            </Badge>
          ))}
          <Badge variant="outline">+{names.length}</Badge>
        </div>
        {names.slice(0, names.length - hidden).map((item) => (
          <Tag key={item.id} name={item.name} truncated={fit.truncated} />
        ))}
        {hidden > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={`분류 ${hidden}개 더 보기. 전체 분류: ${all}`}
                className="focus-visible:ring-ring/50 shrink-0 rounded-full outline-none focus-visible:ring-3"
              >
                <Badge variant="outline">+{hidden}</Badge>
              </button>
            </TooltipTrigger>
            <TooltipContent className="[overflow-wrap:anywhere]">{all}</TooltipContent>
          </Tooltip>
        )}
      </div>
    </TooltipProvider>
  )
}

/** 상세처럼 모든 분류를 줄바꿈해 보이는 자리. */
export function CategoryBadges({
  categories,
  deletedIds,
}: {
  categories: readonly { id: string; name: string }[]
  deletedIds?: ReadonlySet<string>
}) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="text-sm leading-5 font-bold">분류</p>
      {categories.length === 0 ? (
        <p className="text-muted-foreground text-sm leading-5">분류 없음</p>
      ) : (
        <ul aria-label="분류" className="flex min-w-0 flex-wrap gap-1">
          {sortCategories(categories).map((item) => {
            const deleted = deletedIds?.has(item.id)
            return (
              <li key={item.id} className="max-w-full min-w-0">
                <Badge
                  variant="outline"
                  className={cn(
                    'h-auto min-h-5 max-w-full [overflow-wrap:anywhere] whitespace-normal',
                    deleted && 'border-destructive/40 text-destructive',
                  )}
                >
                  {categoryLabel(item.name) + (deleted ? ' (삭제됨)' : '')}
                </Badge>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
