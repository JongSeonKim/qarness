function hasFinal(word: string) {
  const last = word.trimEnd().slice(-1)
  const code = last.charCodeAt(0)
  return code >= 0xac00 && code <= 0xd7a3 ? (code - 0xac00) % 28 > 0 : /[lmnr013678]/i.test(last)
}

export function objectParticle(word: string) {
  return hasFinal(word) ? '을' : '를'
}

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
