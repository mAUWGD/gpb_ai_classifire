async function request(path, { signal, body, key, etag, snapshot = false } = {}) {
  const headers = {}
  if (body) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  if (etag) headers['If-None-Match'] = etag
  const timeout = AbortSignal.timeout(8000)
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers,
    body: body && JSON.stringify(body),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    cache: 'no-store',
    credentials: 'same-origin',
  })
  if (snapshot && response.status === 304) return null
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/v1/auth/')) {
      window.dispatchEvent(new Event('support-session-expired'))
    }
    const { error } = await response.json().catch(() => ({}))
    throw Object.assign(new Error(error?.message ?? (response.status === 429 ? 'Слишком много попыток входа. Попробуйте позже.' : 'Сервис поддержки временно недоступен.')), {
      status: response.status,
      reason: error?.details?.reason,
    })
  }
  const data = await response.json()
  return snapshot ? { data, etag: response.headers.get('ETag') } : data
}

export function getSession(signal) {
  return request('/v1/auth/me', { signal })
}

export function login(clientId, password) {
  return request('/v1/auth/login', { body: { client_id: clientId, password } })
}

export function register(name, email, password) {
  return request('/v1/auth/register', { body: { name, email, password } })
}

export function logout() {
  return request('/v1/auth/logout', { body: {} })
}

export async function sendMessage(message, signal) {
  const { conversationId, text, key } = message
  const options = { signal, key, body: { text, channel: 'web_chat' } }
  if (conversationId) {
    try {
      return await request(`/v1/conversations/${encodeURIComponent(conversationId)}/messages`, options)
    } catch (error) {
      if (error.status !== 409 || error.reason !== 'conversation_closed') throw error
    }
  }
  return request('/v1/requests', options)
}

export function getConversation(id, signal, etag) {
  return request(`/v1/conversations/${encodeURIComponent(id)}`, { signal, etag, snapshot: true })
}

export function sendFeedback(id, helpful) {
  return request(`/v1/requests/${encodeURIComponent(id)}/feedback`, { body: { helpful } })
}

export async function waitForReply(id, signal) {
  const deadline = Date.now() + 55000
  do {
    const status = await request(`/v1/requests/${encodeURIComponent(id)}`, { signal })
    if (status.status === 'done' || status.status === 'failed') return status
    await new Promise((resolve) => setTimeout(resolve, 1250))
  } while (Date.now() < deadline)
  return null
}
