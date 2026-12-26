async function request(path, { body, signal, key } = {}) {
  const timeout = AbortSignal.timeout(10000)
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers: {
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
    const message = response.status === 401 || response.status === 403
      ? 'Служебный доступ к операторскому API недоступен.'
      : error?.message ?? 'Не удалось выполнить запрос.'
    throw Object.assign(new Error(message), { status: response.status })
  }
  return response.json()
}

export function getTickets({ status = '', priority = '', view = 'active', sort = 'priority_desc', offset = 0, signal } = {}) {
  const query = new URLSearchParams({ queue: 'l2', limit: '50', offset: String(offset), view, sort })
  if (status) query.set('status', status)
  if (priority) query.set('priority', priority)
  return request(`/v1/tickets?${query}`, { signal })
}

function ticketPath(id) {
  return `/v1/tickets/${encodeURIComponent(id)}`
}

export function getTicket(id, signal, before) {
  const query = new URLSearchParams({ message_limit: '50' })
  if (before) query.set('before_message', before)
  return request(`${ticketPath(id)}?${query}`, { signal })
}

export function sendTicketReply(id, text, close, key) {
  return request(`${ticketPath(id)}/reply`, { body: { text, close }, key })
}

export function updateTicketStatus(id, status) {
  return request(`${ticketPath(id)}/status`, { body: { status } })
}
