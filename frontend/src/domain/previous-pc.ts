// 다른 PC로 바꾼 브라우저에만, 계정마다 남긴다.
const storageKey = (userId: string) => `qarness-web:previous-pc:${userId}`

export function rememberPreviousPc(userId: string, name: string) {
  try {
    localStorage.setItem(storageKey(userId), name)
  } catch {
    // 저장이 막혀 있으면 안내를 남기지 못한다.
  }
}

export function readPreviousPc(userId: string) {
  try {
    return localStorage.getItem(storageKey(userId))
  } catch {
    return null
  }
}

export function forgetPreviousPc(userId: string) {
  try {
    localStorage.removeItem(storageKey(userId))
  } catch {
    // 지우지 못해도 연 화면에서는 닫는다.
  }
}
