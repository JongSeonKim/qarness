import { cn } from 'cn'
import type { RefObject } from 'react'

import { AgentMarkdown } from '@/ui/agent-markdown'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/ui/tabs'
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
  hideLabel = false,
}: {
  id: string
  name?: string
  label: string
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
  hideLabel?: boolean
}) {
  const editing = !preview

  return (
    <div className="flex min-w-0 flex-col">
      <label
        htmlFor={editing ? id : undefined}
        className={hideLabel ? 'sr-only' : cn('text-sm leading-5 font-normal', labelGapClassName)}
      >
        {label}
      </label>
      <Tabs value={editing ? 'edit' : 'preview'} onValueChange={(next) => onPreviewChange(next === 'preview')}>
        <TabsList aria-label={`${label} 보기 방식`} data-save-shortcut="">
          <TabsTrigger value="edit" aria-label={`${label} 편집`}>
            편집
          </TabsTrigger>
          <TabsTrigger value="preview" aria-label={`${label} 미리 보기`}>
            미리 보기
          </TabsTrigger>
        </TabsList>
        {/* 두 패널을 모두 두고 비활성 패널만 숨겨 입력 칸의 커서와 스크롤을 그대로 남긴다. */}
        <div className="relative min-w-0">
          <TabsContent
            value="edit"
            forceMount
            tabIndex={-1}
            inert={!editing || undefined}
            style={{ visibility: editing ? 'visible' : 'hidden' }}
          >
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
          </TabsContent>
          <TabsContent
            value="preview"
            forceMount
            tabIndex={0}
            inert={editing || undefined}
            style={{ visibility: editing ? 'hidden' : 'visible' }}
            className="focus-visible:ring-ring/50 absolute inset-0 flex max-w-full min-w-0 flex-col overflow-y-auto rounded-[10px] border px-2.5 py-2 text-sm leading-5 font-normal [overflow-wrap:anywhere] focus-visible:ring-3"
          >
            {value.trim() ? (
              <div className={markdownClassName}>
                <AgentMarkdown newTabLinks>{value}</AgentMarkdown>
              </div>
            ) : (
              <p className="text-muted-foreground">—</p>
            )}
          </TabsContent>
        </div>
      </Tabs>
      {error && (
        <p id={errorId} className="text-danger-foreground mt-1.5 text-xs leading-4 font-normal">
          {error}
        </p>
      )}
    </div>
  )
}
