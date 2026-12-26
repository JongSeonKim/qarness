export async function retryRead(
  button: HTMLButtonElement,
  target: HTMLElement | null,
  refetch: (options: { cancelRefetch: false }) => Promise<{ isSuccess: boolean }>,
) {
  const result = await refetch({ cancelRefetch: false })
  if (result.isSuccess && document.activeElement === button) target?.focus()
}
