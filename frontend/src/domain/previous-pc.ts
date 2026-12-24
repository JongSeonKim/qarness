// 다른 PC로 바꾼 브라우저에만, 계정마다 남긴다. 닫은 뒤에도 어느 요청의 안내였는지는 남긴다.
const storageKey = (userId: string) => `qarness-web:previous-pc:${userId}`

interface Stored {
  request: string
  /** 닫았으면 null이다. */
  name: string | null
}

function read(userId: string): Stored | null {
  try {
    return JSON.parse(localStorage.getItem(storageKey(userId)) ?? 'null') as Stored | null
  } catch {
    return null
  }
}

function write(userId: string, stored: Stored) {
  try {
    localStorage.setItem(storageKey(userId), JSON.stringify(stored))
  } catch {
    // 저장이 막혀 있으면 안내를 남기지 못한다. 연 화면에서는 닫는다.
  }
}

/** 요청마다 한 번만 남긴다. 끝난 요청의 주소를 다시 열어도 닫은 안내는 돌아오지 않는다. */
export function rememberPreviousPc(userId: string, request: string, name: string) {
  if (read(userId)?.request !== request) write(userId, { request, name })
}

export function readPreviousPc(userId: string) {
  return read(userId)?.name ?? null
}

export function closePreviousPc(userId: string) {
  const stored = read(userId)
  if (stored) write(userId, { ...stored, name: null })
}
