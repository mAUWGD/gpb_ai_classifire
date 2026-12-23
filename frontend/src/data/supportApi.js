// The UI uses the same demo client as the rest of the profile.
const clientId = 'CLI-237683'

async function request(path, { signal, body, key } = {}) {
  const headers = { 'X-Client-Id': clientId }
  if (body) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  const timeout = AbortSignal.timeout(8000)
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers,
    body: body && JSON.stringify(body),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    cache: 'no-store',
  })
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}))
    throw Object.assign(new Error(error?.message ?? 'Сервис поддержки временно недоступен.'), {
      status: response.status,
      reason: error?.details?.reason,
    })
  }
  return response.json()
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

export function getConversation(id, signal) {
  return request(`/v1/conversations/${encodeURIComponent(id)}`, { signal })
}

export async function waitForReply(id, signal) {
  const deadline = Date.now() + 30000
  do {
    const status = await request(`/v1/requests/${encodeURIComponent(id)}`, { signal })
    if (status.status === 'done' || status.status === 'failed') return status
    await new Promise((resolve) => setTimeout(resolve, 1250))
  } while (Date.now() < deadline)
  return null
}
