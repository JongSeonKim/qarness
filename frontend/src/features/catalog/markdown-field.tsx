import { cn } from 'cn'
import { type RefObject, useLayoutEffect, useRef } from 'react'

import { AgentMarkdown } from '@/ui/agent-markdown'
import { Button } from '@/ui/button'
import { Textarea } from '@/ui/textarea'

const markdownClassName = [
  'flex min-w-0 max-w-full flex-col gap-2',
  '[&_h1]:text-base [&_h1]:leading-6 [&_h1]:font-semibold',
  '[&_h2]:text-base [&_h2]:leading-6 [&_h2]:font-semibold',
  '[&_h3]:text-sm [&_h3]:leading-5 [&_h3]:font-semibold',
  '[&_p]:my-0',
  '[&_ul]:my-0 [&_ul]:list-disc [&_ul]:pl-5',
  '[&_ol]:my-0 [&_ol]:list-decimal [&_ol]:pl-5',
  '[&_li]:my-0',
  '[&_a]:text-link [&_a]:underline [&_a]:underline-offset-4',
  '[&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-xs [&_code]:leading-4',
  '[&_pre]:my-0 [&_pre]:max-w-full [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-muted [&_pre]:p-2.5 [&_pre]:[overflow-wrap:normal]',
  '[&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_pre_code]:[overflow-wrap:normal]',
  '[&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:font-semibold',
  '[&_td]:border [&_td]:px-2 [&_td]:py-1',
  '[&_blockquote]:my-0 [&_blockquote]:border-l-2 [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground',
].join(' ')

export function MarkdownField({
  id,
  name,
  label,
  groupLabel,
  value,
  onChange,
  preview,
  onPreviewChange,
  minHeightClassName,
  maxLength,
  readOnly,
  inputRef,
  error,
  errorId,
  labelGapClassName = 'mb-1.5',
}: {
  id: string
  name?: string
  label: string
  groupLabel: string
  value: string
  onChange: (value: string) => void
  preview: boolean
  onPreviewChange: (preview: boolean) => void
  minHeightClassName: string
  maxLength?: number
  readOnly?: boolean
  inputRef?: RefObject<HTMLTextAreaElement | null>
  error?: string | null
  errorId?: string
  labelGapClassName?: string
}) {
  const editing = !preview
  const editButton = useRef<HTMLButtonElement>(null)
  const previewButton = useRef<HTMLButtonElement>(null)
  const reveal = useRef<'edit' | 'preview' | null>(null)

  useLayoutEffect(() => {
    const target = reveal.current
    if (!target) return
    reveal.current = null
    const button = target === 'preview' ? previewButton.current : editButton.current
    button?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [preview])

  function choose(next: boolean) {
    // 눌러도 버튼에 초점을 주지 않는 브라우저가 있다. 초점이 폼 밖에 있으면 저장 단축키가 닿지 않는다.
    const button = next ? previewButton.current : editButton.current
    button?.focus({ preventScroll: true })
    if (next === preview) return
    reveal.current = next ? 'preview' : 'edit'
    onPreviewChange(next)
  }

  return (
    <div className="flex min-w-0 flex-col">
      <label htmlFor={editing ? id : undefined} className={cn('text-sm leading-5 font-normal', labelGapClassName)}>
        {label}
      </label>
      <div className="flex min-w-0 flex-col gap-1.5">
        <Textarea
          id={id}
          ref={inputRef}
          name={name}
          maxLength={maxLength}
          readOnly={readOnly}
          hidden={!editing}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          className={cn(minHeightClassName, 'font-mono text-sm leading-5')}
        />
        {!editing && (
          <div
            role="region"
            aria-label={`${label} 미리 보기`}
            className={cn(
              'flex max-w-full min-w-0 flex-col rounded-[10px] border px-2.5 py-2 text-sm leading-5 font-normal [overflow-wrap:anywhere]',
              minHeightClassName,
            )}
          >
            {value.trim() ? (
              <div className={markdownClassName}>
                <AgentMarkdown newTabLinks>{value}</AgentMarkdown>
              </div>
            ) : (
              <p className="text-muted-foreground">내용이 없습니다.</p>
            )}
          </div>
        )}
        {error && (
          <p id={errorId} className="text-danger-foreground text-xs leading-4 font-normal">
            {error}
          </p>
        )}
      </div>
      <div role="group" aria-label={groupLabel} data-save-shortcut="" className="mt-4 flex gap-2">
        <Button
          ref={editButton}
          variant={editing ? 'ghost' : 'outline'}
          size="sm"
          type="button"
          aria-pressed={editing}
          className={editing ? 'bg-muted' : undefined}
          onClick={() => choose(false)}
        >
          편집
        </Button>
        <Button
          ref={previewButton}
          variant={editing ? 'outline' : 'ghost'}
          size="sm"
          type="button"
          aria-pressed={!editing}
          className={editing ? undefined : 'bg-muted'}
          onClick={() => choose(true)}
        >
          미리 보기
        </Button>
      </div>
    </div>
  )
}
