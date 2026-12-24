import type {
  ApprovalCancelled,
  ApprovalConflict,
  ApprovalProgress,
  ApprovalPrompt,
  ApprovalUnavailable,
  ApprovalView,
  PreviousDevice,
} from '@/api/schema.gen'

export type ConfirmationMode = 'none' | 'same_device' | 'disconnected' | 'resume' | 'unsupported'

export function confirmationMode(prompt: ApprovalPrompt): ConfirmationMode {
  if (prompt.kind === 'resume') return 'resume'
  if (prompt.kind === 'initial') return prompt.replaces === null ? 'none' : 'unsupported'
  if (prompt.replaces === 'same_device') return 'same_device'
  if (prompt.replaces === 'disconnected') return 'disconnected'
  return 'unsupported'
}

export function confirmationCopy(prompt: ApprovalPrompt) {
  switch (confirmationMode(prompt)) {
    case 'resume':
      return { question: '이 PC에 다시 로그인할까요?', approve: '다시 로그인' }
    case 'same_device':
      return { question: '이 PC를 다시 등록할까요?', approve: '다시 등록' }
    case 'disconnected':
      return { question: '이 PC를 연결할까요?', approve: '연결' }
    default:
      return { question: '이 PC를 연결할까요?', approve: '연결' }
  }
}

export function endingWork({ running, reviewing }: ApprovalPrompt) {
  return running + reviewing
}

export function waitingWork({ waiting, waitingReview }: ApprovalPrompt) {
  return waiting + waitingReview
}

export function previousDeviceName(device: PreviousDevice | null) {
  return device?.name ?? '이전 PC'
}

export function failedCopy(reason: ApprovalProgress['reason']) {
  if (reason === 'expired') {
    return 'PC가 기한 안에 연결을 마치지 못했습니다. 이 요청으로 바뀐 것은 없습니다. PC에서 다시 시작하세요.'
  }
  return '그사이 연결을 해제했거나, 다른 PC가 연결됐거나, 계정 상태가 바뀌었습니다. 이 요청으로 바뀐 것은 없습니다. PC에서 다시 시작하세요.'
}

export function conflictCopy(view: ApprovalConflict) {
  return {
    title: '다른 PC가 이미 등록돼 있습니다',
    body: `${view.currentDevice.name}이 등록돼 있습니다. 이 PC로 바꾸려면 PC에서 「PC 바꾸기」로 다시 시작하세요.`,
  }
}

export function unavailableCopy(view: ApprovalUnavailable) {
  if (view.reason === 'revoked') {
    return {
      title: '이 PC의 연결은 끝났습니다',
      body: '연결을 해제했거나, 다른 PC로 바꿨거나, 계정이 비활성화됐던 PC입니다. 계정을 다시 활성화했어도 PC에서 새로 연결해야 합니다.',
      action: '닫기',
    }
  }
  return {
    title: '다시 로그인할 연결이 없습니다',
    body: 'PC에서 새 연결로 다시 시작하세요.',
    action: '닫기',
  }
}

export function cancelledCopy(view: ApprovalCancelled) {
  return {
    title: '연결을 취소했습니다',
    body: '기존 연결과 작업은 그대로입니다.',
    name: view.name,
  }
}

export function pollInterval(phase: ApprovalView['phase'] | undefined) {
  if (phase === 'approved' || phase === 'connecting') return 2000
  if (phase === 'reconnect_required') return 15000
  return false
}
