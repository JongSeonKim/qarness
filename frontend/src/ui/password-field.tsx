import { Eye, EyeOff } from 'lucide-react'
import * as React from 'react'
import { flushSync } from 'react-dom'

import { Button } from '@/ui/button'
import { lockedButtonClass } from '@/ui/form'
import { Input } from '@/ui/input'

/** 칸 밖의 보기 버튼으로 글자를 확인하는 암호 칸. 폼을 보내거나 초기화할 때, 칸이 잠길 때, 페이지를 떠날 때 다시 가린다. */
export function PasswordField({
  label,
  ...props
}: Omit<React.ComponentProps<'input'>, 'type' | 'id'> & { label: string }) {
  const [visible, setVisible] = React.useState(false)
  const id = React.useId()
  const root = React.useRef<HTMLDivElement>(null)

  React.useEffect(() => {
    // 보내는 처리보다 먼저 가려야 브라우저가 암호 칸으로 알아보고 저장을 제안한다.
    // 페이지를 떠날 때도 화면에 바로 반영해야 뒤로 가기로 복원된 화면에 글자가 남지 않는다.
    const hide = () => flushSync(() => setVisible(false))
    const reset = () => setVisible(false)
    const form = root.current?.closest('form')
    window.addEventListener('pagehide', hide)
    form?.addEventListener('submit', hide)
    form?.addEventListener('reset', reset)
    return () => {
      window.removeEventListener('pagehide', hide)
      form?.removeEventListener('submit', hide)
      form?.removeEventListener('reset', reset)
    }
  }, [])

  // 잠긴 동안에도 초점을 잃지 않도록 버튼은 disabled 대신 aria-disabled로 잠근다.
  const locked = props.readOnly === true || props.disabled === true
  // 잠기면 다시 가릴 수 없으므로 스스로 가리고, 풀린 뒤에도 가려 둔다.
  if (locked && visible) setVisible(false)
  const Icon = visible ? EyeOff : Eye
  return (
    <div ref={root} className="grid gap-2">
      <label htmlFor={id}>{label}</label>
      <div className="flex gap-2">
        <Input
          {...props}
          id={id}
          type={visible ? 'text' : 'password'}
          autoCapitalize="off"
          spellCheck={false}
          className="flex-1 [&::-ms-reveal]:hidden"
        />
        <Button
          type="button"
          variant="outline"
          size="icon"
          aria-label={`${label} ${visible ? '숨기기' : '보기'}`}
          aria-controls={id}
          aria-disabled={locked}
          className={lockedButtonClass}
          onClick={() => {
            if (!locked) setVisible(!visible)
          }}
        >
          <Icon aria-hidden />
        </Button>
      </div>
    </div>
  )
}
