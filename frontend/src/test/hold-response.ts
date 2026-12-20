export function holdResponse() {
  let release!: () => void
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  return { pending, release }
}

export function holdRequest() {
  const started = holdResponse()
  const response = holdResponse()
  return {
    started: started.pending,
    waitForRelease() {
      started.release()
      return response.pending
    },
    release: response.release,
  }
}
