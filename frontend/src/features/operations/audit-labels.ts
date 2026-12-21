import type { AuditEvent, AuditItem, AuditOutcome } from '@/api/schema.gen'

export const auditEventLabels: Record<AuditEvent, string> = {
  first_admin_created: '첫 관리자 생성',
  user_created: '사용자 생성',
  password_reset_admin: '관리자가 암호 재설정',
  password_reset_cli: '서버에서 암호 재설정',
  login: '로그인',
  password_changed: '암호 변경',
  account_disabled: '계정 비활성화',
  account_enabled: '계정 활성화',
  role_changed: '역할 변경',
  project_access_changed: '프로젝트 접근 변경',
  project_created: '프로젝트 생성',
  project_updated: '프로젝트 변경',
  project_delete_rejected: '프로젝트 삭제 거절',
  author_key_issued: '작성 키 발급',
  author_key_rotated: '작성 키 교체',
  author_key_revoked: '작성 키 폐기',
  daemon_approved: '실행 환경 연결',
  daemon_replaced: '실행 환경 다시 연결',
  daemon_revoked: '연결 해제',
  session_conflict: '세션 충돌',
  defaults_saved: '기본 설정 저장',
  defaults_applied: '기본 설정 적용',
  install_guide_url_changed: '설치 안내 주소 변경',
  round_assignees_changed: '회차 담당자 변경',
  proposal_approved: '제안 승인',
  proposal_rejected: '제안 거절',
  tc_category_created: 'TC 분류 추가',
  tc_category_renamed: 'TC 분류 이름 변경',
  tc_category_deleted: 'TC 분류 삭제',
}

export const auditOutcomeLabels: Record<AuditOutcome, string> = {
  success: '성공',
  rejected: '거절',
  delivery_failed: '전달 실패',
  failed: '처리 실패',
}

export const auditSourceLabels: Record<AuditItem['source'], string> = {
  server_cli: '서버 CLI',
  s13: '웹 관리',
  web: '웹',
  daemon: '실행 환경',
  author: '작성 도구',
  system: '시스템',
  operator: '배포',
}

export const auditSubjectLabels: Record<AuditItem['subjectType'], string> = {
  user: '사용자',
  project: '프로젝트',
  round: '회차',
  device: '실행 환경',
  author_key: '작성 Agent 키',
  instance: '인스턴스',
  proposal: '제안',
  tc_category: 'TC 분류',
}

const reasonLabels: Record<string, string> = {
  INVALID_CREDENTIALS: '자격 정보가 올바르지 않음',
  INVALID_PAYLOAD: '입력 오류',
  INVALID_INSTALL_GUIDE_URL: '잘못된 설치 안내 주소',
  OUTPUT_FAILED: '결과 전달 실패',
  FORBIDDEN: '권한 없음',
  TTY_REQUIRED: '개인 터미널 필요',
  LOCK_BUSY: '다른 요청에서 변경 중',
  STALE_REVISION: '최신 정보 확인 필요',
  NOT_FOUND: '대상을 찾을 수 없음',
  EMAIL_IN_USE: '이미 사용 중인 이메일',
  ACCOUNT_DISABLED: '비활성 계정',
  SELF_RESET_FORBIDDEN: '본인 암호 재설정 제한',
  SESSION_EXPIRED: '세션 만료',
  TEMPORARY_PASSWORD_EXPIRED: '임시 암호 만료',
  RATE_LIMITED: '시도 횟수 초과',
}

export function auditReason(code: string | null) {
  return code ? (reasonLabels[code] ?? '처리 결과 확인 필요') : null
}

const two = (number: number) => number.toString().padStart(2, '0')

export function formatAuditTime(value: string, reference: Date) {
  const date = new Date(value)
  const monthDay = `${two(date.getMonth() + 1)}-${two(date.getDate())}`
  const time = `${two(date.getHours())}:${two(date.getMinutes())}`
  const year = date.getFullYear() === reference.getFullYear() ? '' : `${date.getFullYear()}-`
  return `${year}${monthDay} ${time}`
}

export function fullAuditTime(value: string) {
  const date = new Date(value)
  const day = `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
  return `${day} ${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`
}
