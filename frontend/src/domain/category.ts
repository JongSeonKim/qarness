interface Category {
  id: string
  name: string
}

/** 필터의 고정 선택지와 같은 이름의 분류를 구분해 표시한다. */
export function categoryLabel(name: string) {
  return /^(?:모든 분류|분류 없음|없음)(?: \(이름\))*$/u.test(name) ? `${name} (이름)` : name
}

export function sortCategories<T extends Category>(items: readonly T[]) {
  return [...items].sort((a, b) => a.name.localeCompare(b.name, 'ko') || a.id.localeCompare(b.id))
}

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

/** 이름 비교와 검색은 공백과 대소문자를 무시한다. */
export function categoryKey(value: string) {
  // 문맥에 따른 시그마 변환을 피하고 대문자 변환 시 여러 글자로 풀리는 문자도 비교한다.
  return Array.from(cleanCategory(value).replaceAll(' ', ''), (letter) =>
    letter === 'ı' ? letter : letter.toLowerCase().toUpperCase().toLowerCase(),
  )
    .join('')
    .normalize('NFC')
}

export const UNCATEGORIZED = 'none'
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/

/** 주소의 분류 조건을 정리한다. 「분류 없음」은 단독이며 분류 ID는 중복 없이 ID 순서로 둔다. */
export function normalizeCategoryFilter(value: unknown) {
  if (typeof value !== 'string') return undefined
  const parts = value.split(',')
  if (parts.includes(UNCATEGORIZED)) return UNCATEGORIZED
  const ids = [...new Set(parts.filter((part) => UUID.test(part)))].sort()
  return ids.length ? ids.join(',') : undefined
}

export function filterIds(filter: string | undefined) {
  return !filter || filter === UNCATEGORIZED ? [] : filter.split(',')
}

export function matchesCategories(categoryIds: readonly string[], filter?: string) {
  if (!filter) return true
  if (filter === UNCATEGORIZED) return categoryIds.length === 0
  return filterIds(filter).every((id) => categoryIds.includes(id))
}

export function categoryFilterText(filter: string | undefined, options: readonly Category[]) {
  if (filter === UNCATEGORIZED) return { short: '분류 없음', full: '분류 없음' }
  const chosen = new Set(filterIds(filter))
  const names = sortCategories(options)
    .filter((item) => chosen.has(item.id))
    .map((item) => categoryLabel(item.name))
  const [first] = names
  if (first === undefined) return { short: '모든 분류', full: '모든 분류' }
  if (names.length === 1) return { short: first, full: first }
  return { short: `${first} 외 ${names.length - 1}개 모두`, full: `${names.join(', ')} 모두` }
}

export function categoryError(value: string) {
  if (value.includes('\0')) return '분류에 사용할 수 없는 문자가 있습니다.'
  const name = cleanCategory(value)
  if (!name) return '이름을 입력하세요.'
  return [...name].length > 50 ? '분류는 공백을 정리한 뒤 50자 이하여야 합니다.' : null
}

export const DELETED_CATEGORY_MESSAGE = '분류가 삭제됐습니다. 해당 태그를 빼고 다시 저장하세요.'
