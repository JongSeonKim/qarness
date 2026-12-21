import { useEffect, useRef, useState } from 'react'

import type { RoundOption } from '@/api/schema.gen'
import { categories, filterCases } from '@/domain/catalog-filter'
import { categoryLabel } from '@/domain/category'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { card } from './screen'
import { toggle } from './search'
export function Picker({
  cases,
  selected,
  change,
}: {
  cases: RoundOption[]
  selected: string[]
  change: (ids: string[]) => void
}) {
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('all')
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
  return (
    <section className={card}>
      <h2>TC 고르기</h2>
      {!cases.length ? (
        <p>TC 없이 회차를 만든 뒤 회차 상세에서 TC를 추가할 수 있습니다.</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <Input
              type="search"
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
                    {name}
                  </SelectItem>
                ))}
                <SelectItem value="none">분류 없음</SelectItem>
              </SelectContent>
            </Select>
            <span role="status">선택 {selected.length}개</span>
          </div>
          <div className="h-72 min-w-0 overflow-auto" ref={list}>
            {rows.length ? (
              <Table aria-label="TC 고르기" className="table-fixed">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-14">선택</TableHead>
                    <TableHead>TC</TableHead>
                    <TableHead className="w-1/3">분류</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((tc) => (
                    <TableRow key={tc.tcId}>
                      <TableCell>
                        <Checkbox
                          aria-label={tc.key + ' ' + tc.name}
                          checked={selected.includes(tc.tcId)}
                          onCheckedChange={() => change(toggle(selected, tc.tcId))}
                        />
                      </TableCell>
                      <TableCell className="whitespace-normal">
                        <div className="muted font-mono text-xs">{tc.key}</div>
                        {tc.name}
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
                  }}
                >
                  모든 조건 해제
                </Button>
              </div>
            )}
          </div>
        </>
      )}
    </section>
  )
}
