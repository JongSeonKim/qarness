import { InboxIcon } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { CategoryRef, RoundOption } from '@/api/schema.gen'
import { filterCases } from '@/domain/catalog-filter'
import { filterIds, UNCATEGORIZED } from '@/domain/category'
import { CategoryFilter } from '@/domain/category-filter'
import { CategoryTags } from '@/domain/category-tags'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { EmptyNotice } from '@/ui/empty-notice'
import { Input } from '@/ui/input'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

import { toggle, useCategorySearch } from './search'
export function Picker({
  cases,
  categories,
  fresh,
  selected,
  change,
  included,
  hintId,
}: {
  included?: Set<string>
  hintId?: string
  cases: RoundOption[]
  categories: CategoryRef[]
  /** 선택지를 새로 읽었을 때만 사라진 분류를 조건에서 뺀다. */
  fresh: boolean
  selected: string[]
  change: (ids: string[]) => void
}) {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useCategorySearch()
  const activeIds = new Set(categories.map((item) => item.id))
  const keptIds = filterIds(category).filter((id) => activeIds.has(id))
  const deletedCondition = fresh && keptIds.length < filterIds(category).length
  const keptCategory = category === UNCATEGORIZED ? category : keptIds.join(',') || undefined
  useEffect(() => {
    if (deletedCondition) setCategory(keptCategory)
  })
  const byId = new Map(categories.map((item) => [item.id, item]))
  const searchInput = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (list.current) list.current.scrollTop = 0
  }, [search, category])
  const rows = filterCases(
    cases.map((tc) => ({ ...tc, key: tc.tcKey })),
    search,
    undefined,
    category,
  )
  const available = rows.filter((tc) => !included?.has(tc.tcId))
  const existing = rows.filter((tc) => included?.has(tc.tcId))
  const filtered = search !== '' || !!category
  // 전체 선택은 지금 보이는 TC만 고르고 푼다. 숨은 선택과 「추가됨」 TC는 그대로 둔다.
  const shownIds = available.map((tc) => tc.tcId)
  const picked = shownIds.filter((id) => selected.includes(id)).length
  const allPicked = picked > 0 && picked === shownIds.length
  function clear() {
    searchInput.current?.focus()
    setSearch('')
    setCategory(undefined)
  }
  return (
    <SectionCard className={included ? 'border-0 bg-transparent p-0' : undefined}>
      {!included && <h2 className="text-sm leading-5 font-semibold">TC 고르기</h2>}
      {!cases.length ? (
        <EmptyNotice
          icon={InboxIcon}
          title="TC가 없습니다."
          description={included ? undefined : 'TC 없이 회차를 만든 뒤 회차 상세에서 TC를 추가할 수 있습니다.'}
          bordered={false}
        />
      ) : (
        <>
          <div className="flex flex-wrap items-end gap-3">
            <label className="flex min-w-0 flex-[2_1_180px] flex-col gap-2 text-sm leading-5 font-medium">
              TC 검색
              <Input
                autoFocus={!!included}
                ref={searchInput}
                type="search"
                onKeyDown={(event) => {
                  // 조합 중이거나 아니거나 Enter는 결과를 유지하고 회차를 제출하지 않는다.
                  if (event.key === 'Enter') event.preventDefault()
                }}
                className="font-normal"
                placeholder="TC 키 또는 이름"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            <CategoryFilter value={category} options={categories} onChange={setCategory} className="w-[156px]" />
            <div className="flex h-8 items-center gap-3" role="status">
              {included && <span>추가 가능 {available.length}개</span>}
              <span>TC {selected.length}개 선택</span>
            </div>
          </div>
          <div className="-mx-1 h-72 min-w-0 overflow-auto px-1" ref={list}>
            {included && rows.length > 0 && !available.length && (
              <div className="flex flex-wrap items-center gap-2">
                {filtered ? (
                  <>
                    조건에 맞는 TC가 모두 추가됐습니다.
                    <Button type="button" variant="outline" onClick={clear}>
                      모든 조건 해제
                    </Button>
                  </>
                ) : (
                  '모든 TC가 추가됐습니다.'
                )}
              </div>
            )}
            {rows.length ? (
              <Table flush aria-label="TC 고르기" className="table-fixed border-separate border-spacing-0">
                <TableHeader>
                  <TableRow className="border-b-0">
                    <TableHead className="w-16 border-b">
                      <div className="flex size-6 items-center justify-start">
                        <Checkbox
                          className="relative before:absolute before:-inset-1 before:content-['']"
                          onKeyDown={toggleOnEnter}
                          aria-label="보이는 TC 모두 선택"
                          disabled={!shownIds.length}
                          checked={allPicked ? true : picked > 0 && 'indeterminate'}
                          onCheckedChange={() =>
                            change(
                              allPicked
                                ? selected.filter((id) => !shownIds.includes(id))
                                : [...new Set([...selected, ...shownIds])],
                            )
                          }
                        />
                      </div>
                    </TableHead>
                    <TableHead className="border-b">TC</TableHead>
                    <TableHead className="w-[156px] border-b">분류</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody className="[&_tr:last-child>*]:border-b-0">
                  {[...available, ...existing].map((tc) => (
                    <TableRow
                      key={tc.tcId}
                      className="border-b-0"
                      data-state={!included?.has(tc.tcId) && selected.includes(tc.tcId) ? 'selected' : undefined}
                    >
                      <TableCell className="border-b">
                        <div className="flex size-6 items-center justify-start">
                          <Checkbox
                            className="relative before:absolute before:-inset-1 before:content-['']"
                            onKeyDown={toggleOnEnter}
                            disabled={included?.has(tc.tcId)}
                            aria-label={tc.key + ' ' + tc.name}
                            checked={selected.includes(tc.tcId) || !!included?.has(tc.tcId)}
                            onCheckedChange={() => change(toggle(selected, tc.tcId))}
                          />
                        </div>
                      </TableCell>
                      <TableCell className="border-b whitespace-normal">
                        <div className="flex min-h-[26px] min-w-0 flex-col justify-center">
                          <div className="min-w-0">
                            <span className="muted font-mono text-xs leading-4 whitespace-nowrap">{tc.key}</span>{' '}
                            <span className="text-sm leading-5 font-medium">{tc.name}</span>
                          </div>
                          {included?.has(tc.tcId) && (
                            <span className="muted block text-xs leading-4 font-medium">추가됨</span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="border-b">
                        <CategoryTags categories={tc.categoryIds.flatMap((id) => byId.get(id) ?? [])} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                조건에 맞는 TC가 없습니다.
                <Button type="button" variant="outline" onClick={clear}>
                  모든 조건 해제
                </Button>
              </div>
            )}
          </div>
        </>
      )}
      {included && (
        <p id={hintId} className="muted min-h-5">
          {hintId && available.length > 0 ? '추가할 TC를 선택하세요.' : ''}
        </p>
      )}
    </SectionCard>
  )
}
