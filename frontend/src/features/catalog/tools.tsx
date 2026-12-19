import { useRef, useState } from 'react'

import { createTool, editTool, tools } from '@/api/catalog'
import type { ToolOutput } from '@/api/schema.gen'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Textarea } from '@/ui/textarea'

import { CatalogForm } from './catalog-form'

export function ToolForm({
  userId,
  projectId,
  current,
  done,
}: {
  userId: string
  projectId: string
  current?: ToolOutput
  done: () => void
}) {
  const [browser, setBrowser] = useState(current ? (current.requiresBrowserSession ? 'yes' : 'no') : '')
  const [browserError, setBrowserError] = useState(false)
  const browserTrigger = useRef<HTMLButtonElement>(null)

  function save(form: FormData) {
    const input = {
      name: formText(form, 'name'),
      purpose: formText(form, 'purpose'),
      requiresBrowserSession: formText(form, 'browser') === 'yes',
      bodyMarkdown: formText(form, 'body'),
    }
    return current
      ? editTool(projectId, current.id, { ...input, expectedRevision: current.revision })
      : createTool(projectId, input)
  }

  return (
    <CatalogForm
      title={current ? 'Tool 정의 편집' : 'Tool 정의 만들기'}
      save={save}
      refresh={[tools(userId, projectId).queryKey]}
      done={done}
      validate={() => {
        if (browser) {
          setBrowserError(false)
          return true
        }
        setBrowserError(true)
        browserTrigger.current?.focus()
        return false
      }}
    >
      <label>
        이름
        <Input name="name" required maxLength={100} defaultValue={current?.name} />
      </label>
      <label>
        용도
        <Input name="purpose" required maxLength={100} defaultValue={current?.purpose} />
      </label>
      <SelectField>
        브라우저 세션
        <Select
          name="browser"
          value={browser}
          onValueChange={(value) => {
            setBrowser(value)
            setBrowserError(false)
          }}
        >
          <SelectTrigger
            ref={browserTrigger}
            aria-label="브라우저 세션"
            aria-invalid={browserError || undefined}
            aria-describedby={browserError ? 'tool-browser-error' : undefined}
            className="w-full"
          >
            <SelectValue placeholder="선택" />
          </SelectTrigger>
          <SelectContent aria-label="브라우저 세션">
            <SelectItem value="yes">필요</SelectItem>
            <SelectItem value="no">필요 없음</SelectItem>
          </SelectContent>
        </Select>
        {browserError && (
          <p id="tool-browser-error" className="text-destructive text-sm font-normal">
            브라우저가 필요한지 선택하세요
          </p>
        )}
      </SelectField>
      <label>
        사용 방법
        <Textarea name="body" rows={5} maxLength={60000} defaultValue={current?.bodyMarkdown} />
      </label>
    </CatalogForm>
  )
}
