import { useCallback, useEffect, useRef, useState } from 'react'
import { getTicket, getTickets, sendTicketReply, updateTicketStatus } from '../data/operatorApi.js'
import './OperatorPage.css'

const statuses = {
  open: 'Открыт',
  awaiting_operator: 'Ожидает оператора',
  awaiting_client: 'Ожидает клиента',
  resolved: 'Решён',
}
const priorities = { critical: 'Критический', high: 'Высокий', normal: 'Обычный', low: 'Низкий' }
const authors = { client: 'Клиент', operator: 'Оператор', agent: 'Агент' }
const events = {
  routed_l2: 'Передан оператору',
  escalated: 'Передан на ручную проверку',
  status_changed: 'Изменён статус',
  operator_reply: 'Ответ оператора',
  operator_action: 'Действие зафиксировано',
  sla_breach: 'Срок SLA истёк',
}
const formatter = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' })

function dateLabel(value) {
  return value ? formatter.format(new Date(value)) : '—'
}

function Filter({ title, value, onChange, options, all }) {
  return (
    <label>
      {title}
      <select aria-label={title} value={value} onChange={(event) => onChange(event.target.value)}>
        {all && <option value="">{all}</option>}
        {Object.entries(options).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
    </label>
  )
}

export function OperatorPage() {
  const [token, setToken] = useState(null)
  const [loginError, setLoginError] = useState('')
  const [checking, setChecking] = useState(false)
  const expire = useCallback(() => {
    setLoginError('Доступ завершён. Введите токен снова.')
    setToken(null)
  }, [])

  async function signIn(event) {
    event.preventDefault()
    const value = new FormData(event.currentTarget).get('token').trim()
    if (!value || checking) return
    setChecking(true)
    setLoginError('')
    try {
      await getTickets(value)
      setToken(value)
    } catch (error) {
      setLoginError(error.status === 403 ? 'У токена нет роли оператора L2.' : error.message)
    } finally {
      setChecking(false)
    }
  }

  return (
    <div className="operator">
      <header className="operator-header">
        <a href="/demo" aria-label="Вернуться в клиентский кабинет"><img src="/Gazprombank.svg.png" alt="Газпромбанк" /></a>
        <span>Кабинет оператора</span>
        {token && <button onClick={() => setToken(null)}>Выйти</button>}
      </header>
      {token ? <Workspace token={token} onExpire={expire} /> : (
        <main className="sign-in">
          <form className="sign-in__form" onSubmit={signIn}>
            <h1>Вход оператора</h1>
            <label>Токен доступа<input name="token" type="password" required autoComplete="off" /></label>
            {loginError && <p className="sign-in__error" role="alert">{loginError}</p>}
            <button disabled={checking}>{checking ? 'Проверяем…' : 'Войти'}</button>
          </form>
        </main>
      )}
    </div>
  )
}

function Workspace({ token, onExpire }) {
  const [filters, setFilters] = useState({ status: '', priority: '' })
  const [activeId, setActiveId] = useState(null)
  const [offset, setOffset] = useState(0)
  const [revision, setRevision] = useState(0)
  const [queue, setQueue] = useState({ items: [], loading: true, error: '' })

  useEffect(() => {
    const controller = new AbortController()
    getTickets(token, { ...filters, offset, signal: controller.signal }).then(
      ({ items, next_offset }) => {
        if (!controller.signal.aborted) setQueue({ items, nextOffset: next_offset, loading: false, error: '' })
      },
      (error) => {
        if (controller.signal.aborted) return
        if (error.status === 401) onExpire()
        else setQueue({ items: [], loading: false, error: error.message })
      },
    )
    return () => controller.abort()
  }, [filters, offset, revision, token, onExpire])

  function refresh() {
    setQueue((current) => ({ ...current, loading: true, error: '' }))
    setRevision((value) => value + 1)
  }

  function filter(key, value) {
    setQueue({ items: [], loading: true, error: '' })
    setOffset(0)
    setFilters((current) => ({ ...current, [key]: value }))
  }

  function changePage(nextOffset) {
    setQueue({ items: [], loading: true, error: '' })
    setOffset(nextOffset)
  }

  return (
    <main className="operator-main">
      <div className="operator-heading">
        <h1>Очередь тикетов L2</h1>
        <button className="operator-button" onClick={refresh} disabled={queue.loading}>Обновить</button>
      </div>
      <div className="operator-columns">
        <section className="operator-card operator-queue" aria-label="Очередь тикетов">
          <div className="operator-filters">
            <Filter title="Статус" value={filters.status} onChange={(value) => filter('status', value)} options={statuses} all="Все статусы" />
            <Filter title="Приоритет" value={filters.priority} onChange={(value) => filter('priority', value)} options={priorities} all="Все приоритеты" />
          </div>
          {queue.loading && <p role="status">Загружаем очередь…</p>}
          {queue.error && <p role="alert" className="sign-in__error">{queue.error}</p>}
          {!queue.loading && !queue.error && !queue.items.length && <p>По этим условиям тикетов нет.</p>}
          <ul className="operator-ticket-list">
            {queue.items.map((item) => (
              <li key={item.ticket_id}>
                <button type="button" aria-pressed={item.ticket_id === activeId} onClick={() => setActiveId(item.ticket_id)}>
                  <strong>{item.summary || item.ticket_id}</strong>
                  <span>{item.ticket_id} · {statuses[item.status] ?? item.status}</span>
                  <span className={item.sla_breached ? 'sign-in__error' : ''}>
                    {priorities[item.priority] ?? item.priority}{item.sla_breached ? ' · SLA просрочен' : ''}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {(offset > 0 || queue.nextOffset != null) && (
            <div className="operator-status">
              <button className="operator-button" disabled={queue.loading || !offset} onClick={() => changePage(Math.max(0, offset - 50))}>Назад</button>
              <span>Страница {offset / 50 + 1}</span>
              <button className="operator-button" disabled={queue.loading || queue.nextOffset == null} onClick={() => changePage(queue.nextOffset)}>Далее</button>
            </div>
          )}
        </section>
        {activeId ? (
          <Ticket key={activeId} id={activeId} token={token} revision={revision} onUpdate={refresh} onExpire={onExpire} />
        ) : <section className="operator-card"><p>Выберите тикет, чтобы открыть переписку.</p></section>}
      </div>
    </main>
  )
}

function Ticket({ id, token, revision, onUpdate, onExpire }) {
  const [ticket, setTicket] = useState(null)
  const [older, setOlder] = useState(null)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [nextStatus, setNextStatus] = useState('')
  const [text, setText] = useState('')
  const [close, setClose] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [notice, setNotice] = useState('')
  const lastReply = useRef(null)

  useEffect(() => {
    const controller = new AbortController()
    getTicket(token, id, controller.signal).then(
      (data) => {
        if (controller.signal.aborted) return
        setTicket(data)
        setOlder(null)
        setNextStatus(data.status)
        setLoadError('')
      },
      (failure) => {
        if (controller.signal.aborted) return
        if (failure.status === 401) onExpire()
        else setLoadError(failure.message)
      },
    )
    return () => controller.abort()
  }, [id, revision, token, onExpire])

  async function save(action, successMessage) {
    if (saving) return
    setSaving(true)
    setError('')
    setNotice('')
    try {
      await action()
      setNotice(successMessage)
      onUpdate()
    } catch (failure) {
      if (failure.status === 401) onExpire()
      else setError(failure.message)
    } finally {
      setSaving(false)
    }
  }

  async function loadOlder() {
    setLoadingOlder(true)
    setError('')
    try {
      const page = await getTicket(token, id, undefined, older?.previous_message ?? ticket.previous_message)
      setOlder((existing) => ({
        messages: [...page.messages, ...(existing?.messages ?? [])],
        agent_context: [...page.agent_context, ...(existing?.agent_context ?? [])],
        previous_message: page.previous_message,
      }))
    } catch (failure) {
      if (failure.status === 401) onExpire()
      else setError(failure.message)
    } finally {
      setLoadingOlder(false)
    }
  }

  function reply(event) {
    event.preventDefault()
    const trimmed = text.trim()
    if (!trimmed || saving) return
    if (lastReply.current?.text !== trimmed || lastReply.current?.close !== close) {
      lastReply.current = { text: trimmed, close, key: crypto.randomUUID() }
    }
    const { key } = lastReply.current
    save(async () => {
      const result = await sendTicketReply(token, id, trimmed, close, key)
      lastReply.current = null
      setTicket((current) => ({ ...current, status: result.status }))
      setNextStatus(result.status)
      setText('')
      setClose(false)
    }, close ? 'Ответ отправлен, тикет закрыт.' : 'Ответ отправлен.')
  }

  function changeStatus(event) {
    event.preventDefault()
    if (nextStatus === ticket.status) return
    save(async () => {
      const result = await updateTicketStatus(token, id, nextStatus)
      setTicket((current) => ({ ...current, status: result.status }))
    }, 'Статус обновлён.')
  }

  if (!ticket) return (
    <section className="operator-card">
      {loadError ? <p role="alert" className="sign-in__error">{loadError}</p> : <p role="status">Загружаем тикет…</p>}
    </section>
  )

  const contextByMessage = new Map([...(older?.agent_context ?? []), ...ticket.agent_context]
    .map((item) => [item.message_id, item]))
  const previousMessage = older ? older.previous_message : ticket.previous_message
  return (
    <section className="operator-card operator-detail" aria-label="Карточка тикета">
      <header>
        <h2>{ticket.ticket_id}</h2>
        <p>{ticket.summary}</p>
      </header>
      <dl className="operator-meta">
        <div><dt>Статус</dt><dd>{statuses[ticket.status] ?? ticket.status}</dd></div>
        <div><dt>Сложность</dt><dd>{ticket.complexity ?? '—'}</dd></div>
        <div><dt>Приоритет</dt><dd>{priorities[ticket.priority] ?? ticket.priority}</dd></div>
        <div><dt>Категория</dt><dd>{[ticket.category, ticket.subcategory].filter(Boolean).join(' / ') || '—'}</dd></div>
        <div><dt>Срок SLA</dt><dd className={ticket.sla_breached ? 'sign-in__error' : ''}>{dateLabel(ticket.sla_due_at)}{ticket.sla_breached ? ' · Просрочен' : ''}</dd></div>
        {ticket.reason && <div><dt>Причина передачи</dt><dd>{ticket.reason}</dd></div>}
        {ticket.assignee && <div><dt>Ответственный</dt><dd>{ticket.assignee}</dd></div>}
      </dl>
      <form className="operator-status" onSubmit={changeStatus}>
        <Filter title="Новый статус" value={nextStatus} onChange={setNextStatus} options={statuses} />
        <button className="operator-button" disabled={saving || nextStatus === ticket.status}>Сохранить статус</button>
      </form>
      {loadError && <p role="alert" className="sign-in__error">{loadError}</p>}
      <h3>Переписка</h3>
      {previousMessage && <button className="operator-button" onClick={loadOlder} disabled={loadingOlder}>Загрузить более ранние сообщения</button>}
      <ol className="operator-messages">
        {[...(older?.messages ?? []), ...ticket.messages].map((message) => {
          const draft = contextByMessage.get(message.id)?.operator_draft
          return (
            <li key={message.id}>
              <div className="operator-message-heading"><strong>{authors[message.author] ?? message.author}</strong><time dateTime={message.created_at}>{dateLabel(message.created_at)}</time></div>
              <p>{message.text}</p>
              {draft?.text && (
                <details>
                  <summary>Черновик агента</summary>
                  <p>{draft.text}</p>
                  {!!draft.sources?.length && <ul>{draft.sources.map((source) => <li key={source}>{source}</li>)}</ul>}
                  <button type="button" className="operator-button" onClick={() => setText(draft.text.slice(0, 4000))} disabled={saving || !!text.trim()}>Вставить в ответ</button>
                </details>
              )}
            </li>
          )
        })}
      </ol>
      <form className="operator-reply" onSubmit={reply}>
        <label>Ответ клиенту<textarea rows={4} maxLength={4000} required value={text} onChange={(event) => setText(event.target.value)} disabled={saving} /></label>
        <div>
          <label className="operator-checkbox"><input type="checkbox" checked={close} onChange={(event) => setClose(event.target.checked)} disabled={saving} /> Закрыть тикет после ответа</label>
          <button className="operator-button operator-button--primary" disabled={saving || !text.trim()}>Отправить ответ</button>
        </div>
      </form>
      {error && <p role="alert" className="sign-in__error">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!!ticket.events.length && (
        <details className="operator-events">
          <summary>История событий</summary>
          <ul>{ticket.events.map((event, index) => (
            <li key={`${event.created_at}-${index}`}>{dateLabel(event.created_at)} · {events[event.type] ?? event.type}
              {event.payload?.to && ` · ${statuses[event.payload.to] ?? event.payload.to}`}
              {event.payload?.by && ` · ${event.payload.by}`}
            </li>
          ))}</ul>
        </details>
      )}
    </section>
  )
}
