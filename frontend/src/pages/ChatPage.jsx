import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, History, MessageCircle, Plus, Search, SendHorizontal, X } from 'lucide-react'
import { getConversation, sendMessage, waitForReply } from '../data/supportApi.js'

const historyKey = 'gpb-support-threads'
const quickQuestions = ['Как заказать выписку по счёту?', 'Где найти чат поддержки банка в приложении?', 'Как увеличить лимит на переводы?']
const ticketStatuses = {
  open: 'Ожидает оператора',
  awaiting_operator: 'Ожидает оператора',
  awaiting_client: 'Ожидает вашего ответа',
  resolved: 'Решён',
}
const greeting = {
  id: 'welcome',
  author: 'agent',
  text: 'Здравствуйте, Анна! Чем могу помочь?',
}

function readHistory() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(historyKey) ?? '[]')
    return Array.isArray(saved) ? saved : []
  } catch {
    return []
  }
}

function chatDate(createdAt) {
  return new Date(createdAt).toLocaleString('ru-RU', {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
  })
}

export function ChatPage({ onNavigate }) {
  const [chats, setChats] = useState(readHistory)
  const [activeId, setActiveId] = useState(() => chats[0]?.id ?? null)
  const [conversation, setConversation] = useState(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(null)
  const [error, setError] = useState('')
  const [readError, setReadError] = useState('')
  const [revision, setRevision] = useState(0)
  const [search, setSearch] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const listRef = useRef(null)
  const operationRef = useRef(null)

  const current = conversation?.conversation_id === activeId ? conversation : null
  const messages = [greeting, ...(current?.messages ?? [])]

  useEffect(() => {
    try {
      sessionStorage.setItem(historyKey, JSON.stringify(chats))
    } catch {
      // The current session can continue if browser storage is unavailable or full.
    }
  }, [chats])

  useEffect(() => {
    if (!activeId) return
    const controller = new AbortController()
    let timer

    async function refresh() {
      try {
        const next = await getConversation(activeId, controller.signal)
        if (!controller.signal.aborted) {
          setConversation(next)
          setReadError('')
        }
      } catch {
        if (!controller.signal.aborted) setReadError('Не удалось обновить переписку. Повторяем подключение…')
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 3000)
      }
    }

    refresh()
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [activeId, revision])

  useEffect(() => () => operationRef.current?.abort(), [])

  useEffect(() => {
    const list = listRef.current
    if (list) list.scrollTop = list.scrollHeight
  }, [activeId, messages.length, busy])

  async function submit(action) {
    if (operationRef.current) return
    const controller = new AbortController()
    operationRef.current = controller
    setBusy(true)
    setError('')
    setRetry(null)
    try {
      if (!action.requestId) {
        const accepted = await sendMessage(action, controller.signal)
        if (controller.signal.aborted) return
        action = { ...action, requestId: accepted.request_id }
        setActiveId(accepted.conversation_id)
        setChats((previous) => {
          const existing = previous.find(({ id }) => id === accepted.conversation_id)
          const chat = existing ?? {
            id: accepted.conversation_id,
            title: action.text.slice(0, 60),
            createdAt: new Date().toISOString(),
          }
          return [chat, ...previous.filter(({ id }) => id !== chat.id)]
        })
        setDraft('')
        setRevision((value) => value + 1)
      }
      const result = await waitForReply(action.requestId, controller.signal)
      if (controller.signal.aborted) return
      if (!result) {
        setError('Обращение принято. Ответ ещё готовится.')
        setRetry(action)
      } else if (result.status === 'failed') {
        setError('Не удалось обработать обращение. Напишите снова.')
      }
      setRevision((value) => value + 1)
    } catch (failure) {
      if (controller.signal.aborted) return
      if (!failure.status || failure.status >= 500) setRetry(action)
      setError(failure.status ? failure.message : 'Не удалось получить ответ от поддержки. Проверьте подключение.')
    } finally {
      if (operationRef.current === controller) operationRef.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  function send(text) {
    const value = text.trim()
    if (!value || busy || retry) return
    submit({ text: value, conversationId: activeId, key: crypto.randomUUID() })
  }

  function openChat(id) {
    if (operationRef.current) return
    setActiveId(id)
    setDraft('')
    setError('')
    setReadError('')
    setRetry(null)
    setHistoryOpen(false)
  }

  const visibleHistory = chats.filter((item) => item.title.toLowerCase().includes(search.toLowerCase()))

  return (
    <div className="chat-page">
      <div className="chat-shell card">
        {historyOpen && <button className="chat-history-backdrop" onClick={() => setHistoryOpen(false)} aria-label="Закрыть историю чатов" />}
        <aside className={`chat-history${historyOpen ? ' chat-history--open' : ''}`}>
          <div className="chat-history__top">
            <h2>История чатов</h2>
            <button className="icon-btn icon-btn--small" onClick={() => setHistoryOpen(false)} aria-label="Закрыть историю чатов"><X size={16} /></button>
          </div>
          <label className="chat-search">
            <Search size={16} />
            <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Поиск в истории" />
          </label>
          <div className="chat-history__list">
            {visibleHistory.map((item) => (
              <button key={item.id} className={`chat-history__item${activeId === item.id ? ' chat-history__item--active' : ''}`} onClick={() => openChat(item.id)} disabled={busy}>
                <span className="chat-history__icon"><MessageCircle size={17} /></span>
                <span><b>{item.title}</b><small>{chatDate(item.createdAt)}</small></span>
              </button>
            ))}
            {!visibleHistory.length && <p className="muted-small chat-history__empty">{search ? 'Ничего не найдено' : 'Здесь появятся ваши обращения'}</p>}
          </div>
          <button className="btn btn--ghost chat-history__new" onClick={() => openChat(null)} disabled={busy}><Plus size={17} /> Новый чат</button>
        </aside>

        <section className="chat-workspace">
          <div className="chat-workspace__header">
            <button className="icon-btn icon-btn--small chat-header-exit" onClick={() => onNavigate('home')} aria-label="На главную"><ArrowLeft size={20} /></button>
            <span className="chat__avatar"><MessageCircle size={18} /></span>
            <div className="chat-workspace__title"><div className="chat__name">Поддержка Газпромбанка</div><div className="chat__status">Демо-чат</div></div>
            <div className="chat-header-actions">
              <button className="icon-btn icon-btn--small" onClick={() => setHistoryOpen(true)} aria-label="История обращений"><History size={17} /></button>
              <button className="icon-btn icon-btn--small" onClick={() => openChat(null)} disabled={busy} aria-label="Новый чат"><Plus size={18} /></button>
            </div>
          </div>
          <div className="chat__messages" ref={listRef} role="log" aria-label="Переписка">
            {messages.map((message) => {
              const ticket = current?.tickets.find(({ ticket_id }) => ticket_id === message.ticket_id)
              return (
                <div key={message.id} className={`chat-msg chat-msg--${message.author === 'client' ? 'user' : 'support'}`}>
                  {message.author === 'operator' && <strong className="chat-msg__detail">Оператор</strong>}
                  <div className="chat-msg__text">{message.text}</div>
                  {ticket && <div className="chat-msg__detail">Тикет {ticket.ticket_id} · {ticketStatuses[ticket.status] ?? ticket.status}</div>}
                </div>
              )
            })}
            {busy && <div className="chat-msg chat-msg--support chat-msg--typing">Обрабатываем обращение…</div>}
          </div>
          {(error || readError) && <div className="chat__notice" role="status">
            <span>{error || readError}</span>
            {retry && <button type="button" className="chat-quick-btn" onClick={() => submit(retry)}>
              {retry.requestId ? 'Проверить статус' : 'Повторить отправку'}
            </button>}
          </div>}
          {!activeId && <div className="chat__quick">
            <div className="chat__quick-row">
              {quickQuestions.map((question) => <button key={question} className="chat-quick-btn" disabled={busy || !!retry} onClick={() => send(question)}>{question}</button>)}
            </div>
          </div>}
          <form className="chat__form" onSubmit={(event) => { event.preventDefault(); send(draft) }}>
            <input className="chat__input" value={draft} onChange={(event) => setDraft(event.target.value)} maxLength={4000} placeholder="Напишите сообщение" aria-label="Текст сообщения" />
            <button type="submit" className="btn btn--primary chat__send" disabled={!draft.trim() || busy || !!retry} aria-label="Отправить"><SendHorizontal size={18} /></button>
          </form>
        </section>
      </div>
    </div>
  )
}
