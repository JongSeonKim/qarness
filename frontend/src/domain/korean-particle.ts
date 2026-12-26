/** 영문과 숫자는 읽는 소리로 받침을 가린다. */
function hasFinal(word: string) {
  const last = word.trimEnd().slice(-1)
  const code = last.charCodeAt(0)
  return code >= 0xac00 && code <= 0xd7a3 ? (code - 0xac00) % 28 > 0 : /[lmnr013678]/i.test(last)
}

export function objectParticle(word: string) {
  return hasFinal(word) ? '을' : '를'
}

/** MacBook(맥북)과 Laptop(랩톱)은 받침으로, default(디폴트)는 모음으로 읽는다. */
function pcHasFinal(name: string) {
  return /(?:[ckp]|[aeiou]t)$/i.test(name.trimEnd()) || hasFinal(name)
}

export function pcObjectParticle(name: string) {
  return pcHasFinal(name) ? '을' : '를'
}

export function pcSubjectParticle(name: string) {
  return pcHasFinal(name) ? '이' : '가'
}

export function pcTopicParticle(name: string) {
  return pcHasFinal(name) ? '은' : '는'
}
