export function cleanCategory(value: string) {
  return (
    value
      .normalize('NFC')
      // Python str.split()은 유니코드 공백 외에 구분 제어 문자 네 개도 공백으로 처리한다.
      // eslint-disable-next-line no-control-regex
      .replace(/[\p{White_Space}\u001c-\u001f]+/gu, ' ')
      .replace(/^ | $/g, '')
  )
}

export function categoryError(value: string) {
  if (value.includes('\0')) return '분류에 NUL 문자를 사용할 수 없습니다.'
  return [...cleanCategory(value)].length > 50 ? '분류는 공백을 정리한 뒤 50자 이하여야 합니다.' : null
}
