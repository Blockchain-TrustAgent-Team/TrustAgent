export async function checkService(name: string): Promise<boolean> {
  try {
    const response = await fetch('/local-health/' + name, {
      signal: AbortSignal.timeout(3000), cache: 'no-store'
    })
    if (!response.ok) return false
    const data = await response.json()
    return data.service === name && data.status === 'ok'
  } catch {
    return false
  }
}
