/** One place that knows how to talk to the loopback control server. */
export type Api = <T>(path: string, body?: unknown) => Promise<T>

type ServerError = { error?: string }

/**
 * Read a response body without assuming JSON.
 *
 * A local proxy or a crashed server can answer with an empty body or an HTML
 * error page; `response.json()` then throws a bare SyntaxError that surfaces as
 * "Unexpected token <". Returning null keeps the failure legible.
 */
async function readPayload(response: Response): Promise<unknown> {
  const maybe = response as Response & { text?: unknown }
  if (typeof maybe.text !== 'function') {
    // Minimal fetch implementations (older polyfills, test doubles) only expose
    // json(); fall back instead of throwing "text is not a function".
    try {
      return await response.json()
    } catch {
      return null
    }
  }
  const text = await response.text()
  if (!text.trim()) return null
  try {
    return JSON.parse(text)
  } catch {
    return null
  }
}

export function createApiClient(readToken: () => string): Api {
  return async <T,>(path: string, body?: unknown): Promise<T> => {
    const headers: Record<string, string> = body
      ? { 'Content-Type': 'application/json', 'X-Control-Token': readToken() }
      : {}
    const response = await fetch(path, {
      method: body ? 'POST' : 'GET',
      headers,
      body: body ? JSON.stringify(body) : undefined
    })
    const data = await readPayload(response)
    if (!response.ok) {
      const message = (data as ServerError | null)?.error
      throw Error(message || `服务返回 ${response.status}，请检查本地控制端日志`)
    }
    if (data === null) {
      throw Error('服务返回了空响应或非 JSON 内容，请确认本地控制端仍在运行')
    }
    return data as T
  }
}
