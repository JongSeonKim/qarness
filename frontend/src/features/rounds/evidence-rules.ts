import type { Evidence, Step } from '@/api/schema.gen'

export const isImage = (file: Evidence) => file.mediaType === 'image/png'

// 서버 파일명으로는 내용을 알 수 없어 종류로 구별한다.
export function fileLabel(step: Step, file: Evidence) {
  if (!isImage(file)) return '텍스트'
  const images = step.evidence.filter(isImage)
  if (images.length < 2) return '이미지'
  return `이미지 ${images.findIndex((item) => item.evidenceId === file.evidenceId) + 1}`
}

export function fileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function fileNotes(step: Step) {
  const notes = Array<string>(step.quarantinedCount ?? 0).fill(
    '이 파일은 비밀값이 들어 있을 수 있어 PC에만 남겼습니다.',
  )
  if (step.missingCount) notes.push(`서버가 PC에서 파일 ${step.missingCount}개를 받지 못했습니다.`)
  return notes
}

export const hasFiles = (step: Step) => step.evidence.length > 0 || fileNotes(step).length > 0

export const unavailableCount = (steps: Step[]) =>
  steps.reduce((sum, step) => sum + (step.quarantinedCount ?? 0) + (step.missingCount ?? 0), 0)

export function findFile(steps: Step[], evidenceId: string) {
  for (const step of steps) {
    const file = step.evidence.find((item) => item.evidenceId === evidenceId)
    if (file) return { step, file }
  }
  return null
}
