import { Link } from '@tanstack/react-router'
import type { FocusEvent, Ref, RefObject } from 'react'

import type { CatalogItem, ProjectView, ToolListItem } from '@/api/schema.gen'
import { CategoryTags } from '@/domain/category-tags'
import { HighlightCell } from '@/domain/highlight'
import { Badge } from '@/ui/badge'
import { formatDate, formatDateTime } from '@/ui/date-time'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { type LatestRuns, LatestRunValue } from './latest-run'
import type { RevisionSearch, ToolListSearch } from './revision-search'

export const catalogListTitleId = 'catalog-list-title'

const listScrollClass =
  'bg-card isolate min-h-20 min-w-0 scroll-pt-10 overflow-auto rounded-[14px] border [&_[data-slot=table-container]]:overflow-visible'
const listHeadClass =
  '[&_th]:bg-card [&_th]:sticky [&_th]:top-0 [&_th]:z-[2] [&_th]:shadow-[inset_0_-1px_var(--border)]'

function revealFocusedRow(event: FocusEvent<HTMLTableSectionElement>) {
  const row = event.target.closest('tr')
  const head = event.currentTarget.closest('table')?.tHead?.rows[0]?.cells[0]
  // 링크가 스크롤 영역 안에 있으면 브라우저는 머리에 가려진 행을 그대로 둔다.
  if (row && head && row.getBoundingClientRect().top < head.getBoundingClientRect().bottom) {
    row.scrollIntoView({ block: 'start', inline: 'nearest' })
  }
}

function latestIds(runs: LatestRuns, tcId: string) {
  const run = typeof runs === 'string' ? undefined : runs.get(tcId)
  return run ? [tcId, run.runId] : [tcId]
}

export function CaseListTable({
  items,
  search,
  project,
  linkRefs,
  onOpen,
  runs,
  tableRef,
}: {
  items: CatalogItem[]
  runs: LatestRuns
  tableRef: Ref<HTMLTableElement>
  search: RevisionSearch
  project: ProjectView
  linkRefs: RefObject<Map<string, HTMLAnchorElement>>
  onOpen: (id: string) => void
}) {
  return (
    <div data-scroll-restoration-id="catalog-list" className={listScrollClass}>
      <Table
        ref={tableRef}
        tabIndex={-1}
        aria-labelledby={catalogListTitleId}
        className="min-w-[692px] table-fixed outline-none focus-visible:outline-none"
      >
        <colgroup>
          <col />
          <col className="w-[132px]" />
          <col className="w-[168px]" />
          <col className="w-[100px]" />
          <col className="w-[96px]" />
        </colgroup>
        <TableHeader className={listHeadClass}>
          <TableRow>
            <TableHead scope="col">TC</TableHead>
            <TableHead scope="col">분류</TableHead>
            <TableHead scope="col">참조 Tool</TableHead>
            <TableHead scope="col">최근 실행</TableHead>
            <TableHead scope="col">수정</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody onFocus={revealFocusedRow}>
          {items.map((item) => (
            <TableRow key={item.id}>
              <TableHead scope="row" className="h-auto py-2 align-middle font-normal whitespace-normal">
                <div className="flex min-w-0 flex-col gap-1">
                  <span id={`tc-key-${item.id}`} className="muted font-mono text-xs leading-4">
                    {item.key}
                  </span>
                  <Link
                    to="/tcs/$caseId"
                    params={{ caseId: item.id }}
                    search={{ ...search, project: project.key }}
                    ref={(node) => {
                      if (node) linkRefs.current.set(item.id, node)
                      else linkRefs.current.delete(item.id)
                    }}
                    onClick={() => onOpen(item.id)}
                    aria-describedby={`tc-key-${item.id}`}
                    className="max-w-full self-start text-sm leading-5 font-medium break-words"
                  >
                    {item.name}
                  </Link>
                </div>
              </TableHead>
              <TableCell>
                <CategoryTags categories={item.categories} />
              </TableCell>
              <TableCell className="whitespace-normal">
                {item.tools.length === 0 ? (
                  <span className="muted">—</span>
                ) : (
                  <div className="flex min-w-0 flex-wrap gap-1">
                    {item.tools.map((tool) => (
                      <Badge key={tool.id} variant="outline" title={tool.name} className="max-w-full">
                        <span className="min-w-0 truncate">{tool.name}</span>
                      </Badge>
                    ))}
                  </div>
                )}
              </TableCell>
              <HighlightCell
                cell={`latest-run:${item.id}`}
                ids={latestIds(runs, item.id)}
                className="whitespace-normal"
              >
                <LatestRunValue runs={runs} tcId={item.id} />
              </HighlightCell>
              <TableCell className="whitespace-nowrap">
                <time dateTime={item.updatedAt} title={formatDateTime(item.updatedAt)}>
                  {formatDate(item.updatedAt)}
                </time>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

export function ToolListTable({
  items,
  search,
  project,
  linkRefs,
  onOpen,
}: {
  items: ToolListItem[]
  search: ToolListSearch
  project: ProjectView
  linkRefs: RefObject<Map<string, HTMLAnchorElement>>
  onOpen: (id: string) => void
}) {
  return (
    <div data-scroll-restoration-id="catalog-list" className={listScrollClass}>
      <Table aria-labelledby={catalogListTitleId} className="min-w-[600px] table-fixed">
        <colgroup>
          <col className="w-[320px]" />
          <col />
          <col className="w-[104px]" />
        </colgroup>
        <TableHeader className={listHeadClass}>
          <TableRow>
            <TableHead scope="col">이름</TableHead>
            <TableHead scope="col">용도</TableHead>
            <TableHead scope="col" className="text-center">
              사용 중인 TC
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody onFocus={revealFocusedRow}>
          {items.map((tool) => (
            <TableRow key={tool.id} className="h-10">
              <TableHead scope="row" className="py-2 align-middle font-normal whitespace-normal">
                <Link
                  to="/tools/$toolId"
                  params={{ toolId: tool.id }}
                  search={{ q: search.q, project: project.key }}
                  ref={(node) => {
                    if (node) linkRefs.current.set(tool.id, node)
                    else linkRefs.current.delete(tool.id)
                  }}
                  onClick={() => onOpen(tool.id)}
                  className="text-sm leading-5 font-medium break-words"
                >
                  {tool.name}
                </Link>
              </TableHead>
              <TableCell className="break-words whitespace-normal">{tool.purpose}</TableCell>
              <TableCell className="text-center tabular-nums">{tool.usedByTcCount}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
