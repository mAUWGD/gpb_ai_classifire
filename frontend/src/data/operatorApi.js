async function request(path, token, { body, signal, key } = {}) {
  const timeout = AbortSignal.timeout(10000)
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body && { 'Content-Type': 'application/json' }),
      ...(key && { 'Idempotency-Key': key }),
    },
    body: body && JSON.stringify(body),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    credentials: 'omit',
    cache: 'no-store',
  })
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}))
    throw Object.assign(new Error(error?.message ?? 'Не удалось выполнить запрос.'), { status: response.status })
  }
  return response.json()
}

export function getTickets(token, { status = '', priority = '', offset = 0, signal } = {}) {
  const query = new URLSearchParams({ queue: 'l2', limit: '50', offset: String(offset) })
  if (status) query.set('status', status)
  if (priority) query.set('priority', priority)
  return request(`/v1/tickets?${query}`, token, { signal })
}

function ticketPath(id) {
  return `/v1/tickets/${encodeURIComponent(id)}`
}

export function getTicket(token, id, signal, before) {
  const query = new URLSearchParams({ message_limit: '50' })
  if (before) query.set('before_message', before)
  return request(`${ticketPath(id)}?${query}`, token, { signal })
}

export function sendTicketReply(token, id, text, close, key) {
  return request(`${ticketPath(id)}/reply`, token, { body: { text, close }, key })
}

export function updateTicketStatus(token, id, status) {
  return request(`${ticketPath(id)}/status`, token, { body: { status } })
}
