import type { Evidence, Step } from '@/api/schema.gen'

export const isImage = (file: Evidence) => file.mediaType === 'image/png'

/** 서버가 정한 파일 이름은 내용을 알려 주지 않으므로 종류로 부른다. 번호는 한 단계에 이미지가 둘 이상일 때만 붙인다. */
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

/** 받은 파일 대신 보이는 안내다. 격리는 파일마다 한 줄, 누락은 단계마다 건수를 합쳐 한 줄이다. */
export function fileNotes(step: Step) {
  const notes = Array<string>(step.quarantinedCount ?? 0).fill(
    '이 파일은 비밀값이 들어 있을 수 있어 PC에만 남겼습니다.',
  )
  if (step.missingCount) notes.push(`서버가 PC에서 파일 ${step.missingCount}개를 받지 못했습니다.`)
  return notes
}

/** 등록·격리·누락 가운데 하나라도 있는 단계다. */
export const hasFiles = (step: Step) => step.evidence.length > 0 || fileNotes(step).length > 0

/** 볼 수 없는 파일 수다. 모든 단계의 격리와 누락을 합친다. */
export const unavailableCount = (steps: Step[]) =>
  steps.reduce((sum, step) => sum + (step.quarantinedCount ?? 0) + (step.missingCount ?? 0), 0)

export function findFile(steps: Step[], evidenceId: string) {
  for (const step of steps) {
    const file = step.evidence.find((item) => item.evidenceId === evidenceId)
    if (file) return { step, file }
  }
  return null
}
