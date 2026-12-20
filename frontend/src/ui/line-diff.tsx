import { cn } from 'cn'
import { diffLines } from 'diff'

const MAX_EDIT_LENGTH = 2000

type LineKind = 'same' | 'removed' | 'added'

interface DiffRow {
  kind: LineKind
  text: string
}

function splitLines(value: string) {
  if (value === '') return []
  const lines = value.split(/\r\n|\n|\r/)
  if (/(\r\n|\n|\r)$/.test(value)) lines.pop()
  return lines
}

function replacedRows(before: string, after: string): DiffRow[] {
  return [
    ...splitLines(before).map((text): DiffRow => ({ kind: 'removed', text })),
    ...splitLines(after).map((text): DiffRow => ({ kind: 'added', text })),
  ]
}

function diffRows(before: string, after: string): DiffRow[] {
  if (before === after) return splitLines(before).map((text): DiffRow => ({ kind: 'same', text }))
  const changes = diffLines(before, after, { maxEditLength: MAX_EDIT_LENGTH })
  if (!changes) return replacedRows(before, after)
  const rows: DiffRow[] = []
  let changed = false
  for (const change of changes) {
    const kind: LineKind = change.added ? 'added' : change.removed ? 'removed' : 'same'
    if (kind !== 'same') changed = true
    for (const text of splitLines(change.value)) rows.push({ kind, text })
  }
  return changed ? rows : replacedRows(before, after)
}

function DiffLine({ kind, text }: DiffRow) {
  const changed = kind !== 'same'
  const display = changed && text === '' ? '(빈 줄)' : text
  return (
    <div
      className={cn(
        'flex min-h-5 min-w-0 items-start gap-1 px-1 text-sm leading-5',
        kind === 'removed' && 'bg-danger text-danger-foreground',
        kind === 'added' && 'bg-success text-success-foreground',
      )}
    >
      {changed && (
        <span aria-hidden="true" className="shrink-0 select-none">
          {kind === 'removed' ? '−' : '+'}
        </span>
      )}
      {kind === 'removed' ? (
        <del className="min-w-0 flex-1 [overflow-wrap:anywhere] whitespace-pre-wrap no-underline">{display}</del>
      ) : kind === 'added' ? (
        <ins className="min-w-0 flex-1 [overflow-wrap:anywhere] whitespace-pre-wrap no-underline">{display}</ins>
      ) : (
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere] whitespace-pre-wrap">{display}</span>
      )}
    </div>
  )
}

function DiffBox({ title, rows }: { title: string; rows: DiffRow[] }) {
  return (
    <section className="flex min-w-0 flex-col gap-2 rounded-[10px] border p-3">
      <h4 className="text-[13px] leading-5 font-semibold">{title}</h4>
      <div className="flex min-w-0 flex-col">
        {rows.map((row, index) => (
          <DiffLine key={index} kind={row.kind} text={row.text} />
        ))}
      </div>
    </section>
  )
}

export function LineDiff({ title, before, after }: { title: string; before: string; after: string }) {
  const rows = diffRows(before, after)
  const beforeRows = rows.filter((row) => row.kind !== 'added')
  const afterRows = rows.filter((row) => row.kind !== 'removed')
  return (
    <div className="@container flex min-w-0 flex-col gap-2">
      <h3 className="text-sm leading-5 font-semibold">{title}</h3>
      <div className="grid min-w-0 grid-cols-1 gap-3 @min-[640px]:grid-cols-2">
        <DiffBox title="변경 전" rows={beforeRows} />
        <DiffBox title="변경 후" rows={afterRows} />
      </div>
    </div>
  )
}
