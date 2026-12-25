import { useState } from 'react'
import { ArrowLeftRight, Receipt, Landmark, CheckCircle2, Send } from 'lucide-react'

const tabs = [
  { id: 'person', label: 'Человеку', icon: <ArrowLeftRight size={18} /> },
  { id: 'services', label: 'Услуги', icon: <Receipt size={18} /> },
  { id: 'requisites', label: 'По реквизитам', icon: <Landmark size={18} /> },
]

const recipients = [
  { id: 'r1', name: 'Мария Иванова', detail: 'переводили 10 декабря' },
  { id: 'r2', name: 'Пётр Козлов', detail: 'по номеру телефона' },
  { id: 'r3', name: 'Елена Соколова', detail: 'за обед в кафе' },
]

const services = [
  { id: 's1', name: 'Мобильная связь', detail: 'МТС, +7 (900) 123-45-67' },
  { id: 's2', name: 'Интернет и ТВ', detail: 'Ростелеком, лицевой счёт •• 8842' },
  { id: 's3', name: 'ЖКУ', detail: 'ЕПД, единица документа •• 7710' },
]

export function TransfersPage({ registered, onNavigate }) {
  if (registered) {
    return <div>
      <h1 className="page-title">Платежи и переводы</h1>
      <div className="card card--pad-lg">
        <p>Для платежей и переводов потребуется открытая карта или счёт.</p>
        <button className="btn btn--primary" style={{ marginTop: 16 }} onClick={() => onNavigate('products')}>Каталог продуктов</button>
      </div>
    </div>
  }
  return <DemoTransfers />
}

function DemoTransfers() {
  const [tab, setTab] = useState('person')
  const [recipient, setRecipient] = useState('')
  const [account, setAccount] = useState('')
  const [serviceId, setServiceId] = useState('')
  const [amount, setAmount] = useState('')
  const [comment, setComment] = useState('')
  const [done, setDone] = useState(null)

  const selectedService = services.find((service) => service.id === serviceId)
  const amountText = amount.trim()
  const numericAmount = Number(amountText.replace(',', '.'))
  const validAmount = /^\d+(?:[.,]\d{1,2})?$/.test(amountText) && Number.isFinite(numericAmount) && numericAmount > 0
  const validRecipient = tab === 'services' ? !!selectedService : !!recipient.trim()
  const canSubmit = validAmount && validRecipient && (tab !== 'requisites' || /^\d{20}$/.test(account.trim()))

  const resetForm = () => {
    setRecipient('')
    setAccount('')
    setServiceId('')
    setAmount('')
    setComment('')
  }

  const submit = (event) => {
    event.preventDefault()
    if (!canSubmit) return
    setDone({ recipient: tab === 'services' ? selectedService.name : recipient.trim(), amount: amountText })
    resetForm()
  }

  return (
    <div>
      <div className="tabbar">
        {tabs.map((item) => (
          <button
            key={item.id}
            className={`tabbar__tab${tab === item.id ? ' tabbar__tab--active' : ''}`}
            onClick={() => {
              if (item.id === tab) return
              setTab(item.id)
              setDone(null)
              resetForm()
            }}
          >
            {item.icon}
            {item.label}
          </button>
        ))}
      </div>

      {done ? (
        <div className="card card--pad-lg" style={{ maxWidth: 560, textAlign: 'center' }}>
          <CheckCircle2 size={48} color="var(--success)" style={{ marginBottom: 12 }} />
          <h2 style={{ marginBottom: 8 }}>Перевод отправлен</h2>
          <p style={{ color: 'var(--text-secondary)', marginBottom: 20 }}>
            {done.recipient}, сумма {done.amount}.
          </p>
          <button className="btn btn--primary" onClick={() => setDone(null)}>
            <Send size={18} /> Сделать ещё перевод
          </button>
        </div>
      ) : (
        <form className="card card--pad-lg transfer-form" onSubmit={submit}>
          {tab === 'person' && (
            <div className="field">
              <span className="field__label">Кому переводим</span>
              <div className="recipient-row">
                {recipients.map((r) => (
                  <button
                    type="button"
                    key={r.id}
                    className={`recipient${recipient === r.name ? ' recipient--active' : ''}`}
                    onClick={() => setRecipient(r.name)}
                  >
                    <span className="recipient__avatar">{r.name[0]}</span>
                    <span>
                      <span className="recipient__name">{r.name}</span>
                      <span className="recipient__detail">{r.detail}</span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {tab === 'services' && (
            <div className="field">
              <span className="field__label">Выберите услугу</span>
              <div className="recipient-row">
                {services.map((s) => (
                  <button
                    type="button"
                    key={s.id}
                    className={`recipient${serviceId === s.id ? ' recipient--active' : ''}`}
                    onClick={() => setServiceId(s.id)}
                  >
                    <span className="recipient__avatar">
                      <Receipt size={18} />
                    </span>
                    <span>
                      <span className="recipient__name">{s.name}</span>
                      <span className="recipient__detail">{s.detail}</span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {tab === 'requisites' && (
            <div className="field">
              <label className="field__label" htmlFor="account">
                Номер счёта получателя
              </label>
              <input
                id="account"
                className="field__input"
                inputMode="numeric"
                placeholder="20-значный номер счёта"
                value={account}
                onChange={(event) => setAccount(event.target.value)}
              />
            </div>
          )}

          {tab !== 'services' && <div className="field">
            <label className="field__label" htmlFor="recipient">
              {tab === 'requisites' ? 'Получатель' : 'Имя получателя'}
            </label>
            <input
              id="recipient"
              className="field__input"
              placeholder={tab === 'requisites' ? 'Например, ООО «Ромашка»' : 'Например, Мария Иванова'}
              value={recipient}
              onChange={(event) => setRecipient(event.target.value)}
            />
          </div>}

          <div className="field">
            <label className="field__label" htmlFor="amount">
              Сумма
            </label>
            <input
              id="amount"
              className="field__input"
              inputMode="decimal"
              placeholder="0 ₽"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
            />
          </div>

          <div className="field">
            <label className="field__label" htmlFor="comment">
              Сообщение получателю (необязательно)
            </label>
            <input
              id="comment"
              className="field__input"
              placeholder="Например: за обед"
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
            <button className="btn btn--primary" type="submit" disabled={!canSubmit}>
              <Send size={18} /> Перевести
            </button>
            <span style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
              Комиссия 0 ₽
            </span>
          </div>
        </form>
      )}
    </div>
  )
}
