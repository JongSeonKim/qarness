import { Link } from '@tanstack/react-router'
import type { RefObject } from 'react'

import type { CatalogItem, ProjectView, ToolListItem } from '@/api/schema.gen'
import { categoryLabel } from '@/domain/category'
import { Badge } from '@/ui/badge'
import { formatDate, formatDateTime } from '@/ui/date-time'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import type { RevisionSearch } from './revision-search'

export const catalogListTitleId = 'catalog-list-title'

export function CaseListTable({
  items,
  search,
  project,
  linkRefs,
  onOpen,
}: {
  items: CatalogItem[]
  search: RevisionSearch
  project: ProjectView
  linkRefs: RefObject<Map<string, HTMLAnchorElement>>
  onOpen: (id: string) => void
}) {
  return (
    <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
      <Table aria-labelledby={catalogListTitleId} className="min-w-[740px] table-fixed">
        <colgroup>
          <col />
          <col className="w-[132px]" />
          <col className="w-[84px]" />
          <col className="w-[200px]" />
          <col className="w-[108px]" />
        </colgroup>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">TC</TableHead>
            <TableHead scope="col">분류</TableHead>
            <TableHead scope="col">저장 버전</TableHead>
            <TableHead scope="col">참조 Tool</TableHead>
            <TableHead scope="col">수정</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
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
              <TableCell className="[overflow-wrap:anywhere] whitespace-normal">
                <span className={item.category ? undefined : 'text-muted-foreground'}>
                  {categoryLabel(item.category)}
                </span>
              </TableCell>
              <TableCell>rev.{item.revision}</TableCell>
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
  project,
  linkRefs,
  onOpen,
}: {
  items: ToolListItem[]
  project: ProjectView
  linkRefs: RefObject<Map<string, HTMLAnchorElement>>
  onOpen: (id: string) => void
}) {
  return (
    <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
      <Table aria-labelledby={catalogListTitleId} className="min-w-[600px] table-fixed">
        <colgroup>
          <col className="w-[320px]" />
          <col />
          <col className="w-[104px]" />
        </colgroup>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">이름</TableHead>
            <TableHead scope="col">용도</TableHead>
            <TableHead scope="col">사용 중인 TC</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((tool) => (
            <TableRow key={tool.id} className="h-10">
              <TableHead scope="row" className="py-2 align-middle font-normal whitespace-normal">
                <Link
                  to="/tools/$toolId"
                  params={{ toolId: tool.id }}
                  search={{ project: project.key }}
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
              <TableCell className="tabular-nums">{tool.usedByTcCount}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
