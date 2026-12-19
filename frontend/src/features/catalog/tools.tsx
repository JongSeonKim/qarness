import { createTool, editTool, tools } from '@/api/catalog'
import type { ToolOutput } from '@/api/schema.gen'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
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
    >
      <label>
        이름
        <Input name="name" required maxLength={100} defaultValue={current?.name} />
      </label>
      <label>
        용도
        <Input name="purpose" required maxLength={100} defaultValue={current?.purpose} />
      </label>
      <label>
        브라우저 세션
        <select name="browser" required defaultValue={current ? (current.requiresBrowserSession ? 'yes' : 'no') : ''}>
          <option value="">선택</option>
          <option value="yes">필요</option>
          <option value="no">필요 없음</option>
        </select>
      </label>
      <label>
        사용 방법
        <Textarea name="body" rows={5} maxLength={60000} defaultValue={current?.bodyMarkdown} />
      </label>
    </CatalogForm>
  )
}
