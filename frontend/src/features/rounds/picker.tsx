import { InboxIcon } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { RoundOption } from '@/api/schema.gen'
import { categories, filterCases } from '@/domain/catalog-filter'
import { categoryLabel } from '@/domain/category'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { EmptyNotice } from '@/ui/empty-notice'
import { Input } from '@/ui/input'
import { SectionCard } from '@/ui/section-card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { toggle } from './search'
export function Picker({
  cases,
  selected,
  change,
  included,
  hintId,
}: {
  included?: Set<string>
  hintId?: string
  cases: RoundOption[]
  selected: string[]
  change: (ids: string[]) => void
}) {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('all')
  const searchInput = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (list.current) list.current.scrollTop = 0
  }, [search, category])
  const rows = filterCases(
    cases.map((tc) => ({ ...tc, key: tc.tcKey })),
    search,
    undefined,
    category === 'all' ? undefined : category,
  )
  const available = rows.filter((tc) => !included?.has(tc.tcId))
  const existing = rows.filter((tc) => included?.has(tc.tcId))
  const filtered = search !== '' || category !== 'all'
  function clear() {
    searchInput.current?.focus()
    setSearch('')
    setCategory('all')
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
          <div className="flex flex-wrap items-center gap-3">
            <Input
              autoFocus={!!included}
              ref={searchInput}
              type="search"
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.nativeEvent.isComposing) event.preventDefault()
              }}
              className="min-w-0 flex-[2_1_180px]"
              placeholder="TC 키 또는 이름"
              aria-label="TC 키 또는 이름"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <Select value={category} onValueChange={setCategory}>
              <SelectTrigger className="min-w-0 flex-[1_1_140px]" aria-label="분류">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="분류">
                <SelectItem value="all">모든 분류</SelectItem>
                {categories(cases).map((name) => (
                  <SelectItem key={name} className="[overflow-wrap:anywhere] whitespace-normal" value={'name:' + name}>
                    {categoryLabel(name)}
                  </SelectItem>
                ))}
                <SelectItem value="none">분류 없음</SelectItem>
              </SelectContent>
            </Select>
            <div className="flex items-center gap-3" role="status">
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
              <Table flush aria-label="TC 고르기" className="table-fixed">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-14">선택</TableHead>
                    <TableHead>TC</TableHead>
                    <TableHead className="w-1/3">분류</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {[...available, ...existing].map((tc) => (
                    <TableRow key={tc.tcId}>
                      <TableCell>
                        <Checkbox
                          disabled={included?.has(tc.tcId)}
                          aria-label={tc.key + ' ' + tc.name}
                          checked={selected.includes(tc.tcId) || !!included?.has(tc.tcId)}
                          onCheckedChange={() => change(toggle(selected, tc.tcId))}
                        />
                      </TableCell>
                      <TableCell className="whitespace-normal">
                        <div className="muted font-mono text-xs">{tc.key}</div>
                        {tc.name} {included?.has(tc.tcId) && <span className="muted block">추가됨</span>}
                      </TableCell>
                      <TableCell className="whitespace-normal">{categoryLabel(tc.category)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                조건에 맞는 TC가 없습니다.
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    setCategory('all')
                    setSearch('')
                    searchInput.current?.focus()
                  }}
                >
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
