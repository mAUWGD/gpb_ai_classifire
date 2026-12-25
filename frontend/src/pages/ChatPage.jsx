import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, History, MessageCircle, Plus, Search, SendHorizontal, X } from 'lucide-react'
import { getConversation, sendFeedback, sendMessage, waitForReply } from '../data/supportApi.js'

const tariffPath = '/v1/public/card-tariffs'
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

function readHistory(historyKey) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(historyKey) ?? '[]')
    return Array.isArray(saved)
      ? saved.filter((chat) => chat?.id).map((chat) => ({ ...chat, conversationId: chat.conversationId ?? chat.id }))
      : []
  } catch {
    return []
  }
}

function chatDate(createdAt) {
  return new Date(createdAt).toLocaleString('ru-RU', {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
  })
}

function updateThread(setThreads, id, patch) {
  setThreads((previous) => ({ ...previous, [id]: { ...previous[id], ...patch } }))
}

function AnswerTools({ message }) {
  const [pending, setPending] = useState(false)
  const [rating, setRating] = useState(null)
  const [error, setError] = useState('')
  const selected = rating ?? message.feedback

  async function rate(helpful) {
    setPending(true)
    setError('')
    try {
      await sendFeedback(message.request_id, helpful)
      setRating(helpful)
    } catch (failure) {
      setError(failure.message)
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="chat-answer-tools">
      {Array.from({ length: message.sources_count }, (_, index) => (
        <a key={index} href={`/v1/requests/${encodeURIComponent(message.request_id)}/sources/${index}`}
          target="_blank" rel="noreferrer">Источник {index + 1}</a>
      ))}
      <span>Ответ помог?</span>
      <button type="button" className="chat-quick-btn" aria-pressed={selected === true}
        disabled={pending || selected === true} onClick={() => rate(true)}>Да</button>
      <button type="button" className="chat-quick-btn" aria-pressed={selected === false}
        disabled={pending || selected === false} onClick={() => rate(false)}>Нет</button>
      {error && <span role="alert">{error}</span>}
    </div>
  )
}

export function ChatPage({ onNavigate, session }) {
  const historyKey = session.email ? `gpb-support-threads:${session.client_id}` : 'gpb-support-threads'
  const [chats, setChats] = useState(() => readHistory(historyKey))
  const [activeId, setActiveId] = useState(() => chats[0]?.id ?? null)
  const [conversations, setConversations] = useState({})
  const [threads, setThreads] = useState({})
  const [draft, setDraft] = useState('')
  const [search, setSearch] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const listRef = useRef(null)
  const operationsRef = useRef(new Map())

  const activeChat = chats.find(({ id }) => id === activeId)
  const conversationId = activeChat?.conversationId
  const current = conversations[activeId]
  const { busy = false, retry, error, readError, optimistic } = threads[activeId] ?? {}
  const welcome = session.name ? { ...greeting, text: `Здравствуйте, ${session.name.split(/\s+/)[0]}! Чем могу помочь?` } : greeting
  const messages = [welcome, ...(current?.messages ?? []), ...(optimistic ? [optimistic] : [])]

  useEffect(() => {
    try {
      sessionStorage.setItem(historyKey, JSON.stringify(chats.filter((chat) => chat.conversationId)))
    } catch {
      // The current session can continue if browser storage is unavailable or full.
    }
  }, [chats, historyKey])

  useEffect(() => {
    if (!activeId || !conversationId || busy) return
    const controller = new AbortController()
    let timer
    let etag

    async function refresh() {
      try {
        const snapshot = await getConversation(conversationId, controller.signal, etag)
        if (!controller.signal.aborted && !operationsRef.current.has(activeId)) {
          if (snapshot) {
            etag = snapshot.etag
            setConversations((previous) => ({ ...previous, [activeId]: snapshot.data }))
          }
          setThreads((previous) => {
            const thread = previous[activeId] ?? {}
            return { ...previous, [activeId]: { ...thread, readError: '', ...(thread.accepted ? { optimistic: null } : {}) } }
          })
        }
      } catch {
        if (!controller.signal.aborted && !operationsRef.current.has(activeId)) {
          updateThread(setThreads, activeId, { readError: 'Не удалось обновить переписку. Повторяем подключение…' })
        }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 3000)
      }
    }

    refresh()
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [activeId, conversationId, busy])

  useEffect(() => {
    const operations = operationsRef.current
    return () => {
      for (const controller of operations.values()) controller.abort()
      operations.clear()
    }
  }, [])

  useEffect(() => {
    const list = listRef.current
    if (list) list.scrollTop = list.scrollHeight
  }, [activeId, messages.length, busy])

  async function refreshAccepted(id, serverId, signal) {
    try {
      const { data: next } = await getConversation(serverId, signal)
      if (!signal.aborted) {
        setConversations((previous) => ({ ...previous, [id]: next }))
        updateThread(setThreads, id, { optimistic: null, readError: '' })
      }
    } catch {
      if (!signal.aborted) updateThread(setThreads, id, { readError: 'Не удалось обновить переписку. Повторяем подключение…' })
    }
  }

  async function submit(id, action) {
    const operations = operationsRef.current
    if (operations.has(id)) return
    const controller = new AbortController()
    operations.set(id, controller)
    let targetId = id
    updateThread(setThreads, targetId, { busy: true, error: '', retry: null })
    try {
      if (!action.requestId) {
        const accepted = await sendMessage(action, controller.signal)
        if (controller.signal.aborted) return
        // A closed server conversation may be replaced by a new one. Preserve the old history.
        if (action.conversationId && action.conversationId !== accepted.conversation_id) {
          targetId = action.key
          operations.delete(id)
          operations.set(targetId, controller)
          updateThread(setThreads, id, { busy: false, optimistic: null })
          updateThread(setThreads, targetId, {
            busy: true, optimistic: { id: action.key, author: 'client', text: action.text },
          })
          setActiveId((selected) => selected === id ? targetId : selected)
        }
        action = { ...action, requestId: accepted.request_id, conversationId: accepted.conversation_id }
        setChats((previous) => {
          const existing = previous.find(({ id }) => id === targetId)
          const chat = { ...(existing ?? {
            id: targetId,
            title: action.text.slice(0, 60),
            createdAt: new Date().toISOString(),
          }), conversationId: accepted.conversation_id }
          return [chat, ...previous.filter(({ id }) => id !== chat.id)]
        })
        updateThread(setThreads, targetId, { accepted: true })
        await refreshAccepted(targetId, action.conversationId, controller.signal)
      }
      const result = await waitForReply(action.requestId, controller.signal)
      if (controller.signal.aborted) return
      if (!result) {
        updateThread(setThreads, targetId, { error: 'Обращение принято. Ответ ещё готовится.', retry: action })
      } else if (result.status === 'failed') {
        updateThread(setThreads, targetId, { error: 'Не удалось обработать обращение. Напишите снова.' })
      }
      await refreshAccepted(targetId, action.conversationId, controller.signal)
    } catch (failure) {
      if (controller.signal.aborted) return
      const retryable = !failure.status || failure.status >= 500
      updateThread(setThreads, targetId, {
        retry: retryable ? action : null,
        error: failure.status ? failure.message : 'Не удалось получить ответ от поддержки. Проверьте подключение.',
        ...(!retryable && !action.requestId ? { optimistic: null } : {}),
      })
    } finally {
      if (operations.get(targetId) === controller) operations.delete(targetId)
      if (!controller.signal.aborted) updateThread(setThreads, targetId, { busy: false })
    }
  }

  function send(text) {
    const value = text.trim()
    if (!value || busy || retry || operationsRef.current.has(activeId)) return
    const key = crypto.randomUUID()
    const id = activeId ?? crypto.randomUUID()
    if (!activeId) {
      setChats((previous) => [{ id, conversationId: null, title: value.slice(0, 60), createdAt: new Date().toISOString() }, ...previous])
      setActiveId(id)
    }
    updateThread(setThreads, id, { accepted: false, optimistic: { id: key, author: 'client', text: value } })
    setDraft('')
    submit(id, { text: value, conversationId, key })
  }

  function openChat(id) {
    setActiveId(id)
    setDraft('')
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
              <button key={item.id} className={`chat-history__item${activeId === item.id ? ' chat-history__item--active' : ''}`} onClick={() => openChat(item.id)}>
                <span className="chat-history__icon"><MessageCircle size={17} /></span>
                <span><b>{item.title}</b><small>{chatDate(item.createdAt)}</small></span>
              </button>
            ))}
            {!visibleHistory.length && <p className="muted-small chat-history__empty">{search ? 'Ничего не найдено' : 'Здесь появятся ваши обращения'}</p>}
          </div>
          <button className="btn btn--ghost chat-history__new" onClick={() => openChat(null)}><Plus size={17} /> Новый чат</button>
        </aside>

        <section className="chat-workspace">
          <div className="chat-workspace__header">
            <button className="icon-btn icon-btn--small chat-header-exit" onClick={() => onNavigate('home')} aria-label="На главную"><ArrowLeft size={20} /></button>
            <span className="chat__avatar"><MessageCircle size={18} /></span>
            <div className="chat-workspace__title"><div className="chat__name">Поддержка Газпромбанка</div><div className="chat__status">Демо-чат</div></div>
            <div className="chat-header-actions">
              <button className="icon-btn icon-btn--small" onClick={() => setHistoryOpen(true)} aria-label="История обращений"><History size={17} /></button>
              <button className="icon-btn icon-btn--small" onClick={() => openChat(null)} aria-label="Новый чат"><Plus size={18} /></button>
            </div>
          </div>
          <div className="chat__messages" ref={listRef} role="log" aria-label="Переписка">
            {messages.map((message) => {
              const ticket = current?.tickets?.find(({ ticket_id }) => ticket_id === message.ticket_id)
              return (
                <div key={message.id} className={`chat-msg chat-msg--${message.author === 'client' ? 'user' : 'support'}`}>
                  {message.author === 'operator' && <strong className="chat-msg__detail">Оператор</strong>}
                  <div className="chat-msg__text">
                    {message.author === 'agent' && message.text.endsWith(tariffPath)
                      ? <>{message.text.slice(0, -tariffPath.length)}<a href={tariffPath} target="_blank" rel="noreferrer">по картам ↗</a></>
                      : message.text}
                  </div>
                  {message.request_id && <AnswerTools message={message} />}
                  {ticket && <div className="chat-msg__detail">Тикет {ticket.ticket_id} · {ticketStatuses[ticket.status] ?? ticket.status}</div>}
                </div>
              )
            })}
            {busy && <div className="chat-msg chat-msg--support chat-msg--typing">Обрабатываем обращение…</div>}
          </div>
          {(error || readError) && <div className="chat__notice" role="status">
            <span>{error || readError}</span>
            {retry && <button type="button" className="chat-quick-btn" onClick={() => submit(activeId, retry)}>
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
