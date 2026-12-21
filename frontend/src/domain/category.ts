export function categoryLabel(value: string | null, empty = '분류 없음') {
  if (!value) return empty
  return /^(?:모든 분류|분류 없음|없음)(?: \(이름\))*$/u.test(value) ? `${value} (이름)` : value
}
