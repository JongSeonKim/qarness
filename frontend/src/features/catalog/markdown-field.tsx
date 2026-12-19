import { cn } from 'cn'
import { type ComponentProps, type KeyboardEvent, type RefObject } from 'react'

import { AgentMarkdown } from '@/ui/agent-markdown'
import { Button } from '@/ui/button'
import { Input } from '@/ui/input'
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
  '[&_table]:block [&_table]:max-w-full [&_table]:overflow-x-auto [&_table]:[overflow-wrap:normal]',
  '[&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_th]:font-semibold',
  '[&_td]:border [&_td]:px-2 [&_td]:py-1',
  '[&_blockquote]:my-0 [&_blockquote]:border-l-2 [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground',
].join(' ')

function submitShortcut(event: KeyboardEvent<HTMLInputElement>) {
  if (event.key !== 'Enter' || (!event.ctrlKey && !event.metaKey) || event.altKey || event.shiftKey) return
  if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.keyCode === 229) return
  event.preventDefault()
  if (event.repeat) return
  event.currentTarget.form?.requestSubmit()
}

export function SaveShortcutInput({ onKeyDown, ...props }: ComponentProps<typeof Input>) {
  return (
    <Input
      {...props}
      onKeyDown={(event) => {
        onKeyDown?.(event)
        if (!event.defaultPrevented) submitShortcut(event)
      }}
    />
  )
}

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
  return (
    <div className="flex min-w-0 flex-col">
      <label htmlFor={editing ? id : undefined} className={cn('text-sm leading-5 font-normal', labelGapClassName)}>
        {label}
      </label>
      <div className="flex min-w-0 flex-col gap-1.5">
        {editing ? (
          <Textarea
            id={id}
            ref={inputRef}
            name={name}
            maxLength={maxLength}
            readOnly={readOnly}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? errorId : undefined}
            className={cn(minHeightClassName, 'font-mono text-sm leading-5')}
          />
        ) : (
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
                <AgentMarkdown>{value}</AgentMarkdown>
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
      <div role="group" aria-label={groupLabel} className="mt-4 flex gap-2">
        <Button
          variant={editing ? 'ghost' : 'outline'}
          size="sm"
          type="button"
          aria-pressed={editing}
          className={editing ? 'bg-muted' : undefined}
          onClick={() => onPreviewChange(false)}
        >
          편집
        </Button>
        <Button
          variant={editing ? 'outline' : 'ghost'}
          size="sm"
          type="button"
          aria-pressed={!editing}
          className={editing ? undefined : 'bg-muted'}
          onClick={() => onPreviewChange(true)}
        >
          미리 보기
        </Button>
      </div>
    </div>
  )
}
