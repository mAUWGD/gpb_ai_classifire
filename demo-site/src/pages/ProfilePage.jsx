import { Cake, Mail, MapPin, MessageCircle, Phone, Search, ShieldCheck } from 'lucide-react'
import { user, userOperations, userProducts } from '../data/user.js'
import { StatusIcon } from '../components/Icon.jsx'

export function ProfilePage({ onNavigate, historyView = false, session }) {
  if (historyView) {
    return <HistoryPage operations={session.email ? [] : userOperations} />
  }

  const registered = Boolean(session.email)
  const name = registered ? session.name : user.name
  const initials = name.split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase()
  const products = registered ? [] : userProducts

  return (
    <div>
      <h1 className="page-title">Мой профиль</h1>
      <p className="page-subtitle">Информация о пользователе и открытые банковские продукты.</p>

      <div className="profile-grid">
        <div className="card card--pad-lg profile-card">
          <div className="avatar">{initials}</div>
          <h2 style={{ fontSize: 20 }}>{name}</h2>
          <div style={{ color: 'var(--primary-strong)', fontWeight: 600, fontSize: 14, marginBottom: 16 }}>
            {registered ? 'Клиент' : user.customerLevel}
          </div>

          <div className="info-list">
            <InfoRow icon={<Mail size={18} />} label="Email" value={registered ? session.email : user.email} />
            {registered ? <>
              <InfoRow icon={<ShieldCheck size={18} />} label="ID клиента" value={session.client_id} />
              <InfoRow icon={<Cake size={18} />} label="Дата регистрации" value={new Date(session.created_at).toLocaleDateString('ru-RU')} />
            </> : <>
              <InfoRow icon={<Phone size={18} />} label="Телефон" value={user.phone} />
              <InfoRow icon={<Cake size={18} />} label="Дата рождения" value={user.birthDate} />
              <InfoRow icon={<MapPin size={18} />} label="Город" value={user.city} />
              <InfoRow icon={<ShieldCheck size={18} />} label="Клиент банка с" value={user.since} />
            </>}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 24, minWidth: 0 }}>
          <div className="card">
            <h2 className="section-title">Открытые продукты</h2>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {!products.length && <p className="muted-small">Открытых продуктов пока нет.</p>}
              {products.map((item) => (
                <div key={item.id} className="user-product">
                  <div>
                    <div className="op-title">{item.name}</div>
                    <div className="op-caption">{item.type} · {item.detail}</div>
                  </div>
                  <div style={{ textAlign: 'right', display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <span className={`badge badge--${item.status}`}>
                      <StatusIcon status={item.status} />
                      {item.statusLabel}
                    </span>
                    <span className="op-amount">{item.balance}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="card">
            <h2 className="section-title">Последние операции</h2>
            <p className="muted-small">Операций пока нет.</p>
            <div style={{ display: 'flex', gap: 10, marginTop: 16, flexWrap: 'wrap' }}>
              <button className="btn btn--ghost btn--sm" onClick={() => onNavigate('history')}>Все операции</button>
              <button className="btn btn--ghost btn--sm" onClick={() => onNavigate('chat')}>
                <MessageCircle size={16} /> Чат поддержки
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function HistoryPage({ operations }) {
  if (!operations.length) return <div><h1 className="page-title">История операций</h1><div className="card">Операций пока нет.</div></div>
  return (
    <div>
      <div className="history-toolbar card">
        <label className="history-search"><Search size={17} /><input placeholder="Поиск операции" /></label>
        <button className="btn btn--secondary btn--sm">Все продукты</button>
        <button className="btn btn--secondary btn--sm">За декабрь <span aria-hidden="true">⌄</span></button>
      </div>

      <div className="card history-list">
        {operations.map((operation, index) => (
          <OperationRow key={operation.id} operation={operation} first={index === 0} />
        ))}
      </div>
    </div>
  )
}

function OperationRow({ operation, first }) {
  const income = operation.amount.startsWith('+')
  return (
    <div className="op-row" style={!first ? { borderTop: '1px solid var(--border)' } : undefined}>
      <div>
        <div className="op-title">{operation.title}</div>
        <div className="op-caption">{operation.category} · {operation.date}</div>
      </div>
      <div className={`op-amount${income ? ' op-amount--in' : ''}`}>{operation.amount}</div>
    </div>
  )
}

function InfoRow({ icon, label, value }) {
  return (
    <div className="info-row">
      <span className="info-row__icon">{icon}</span>
      <div>
        <div className="info-row__label">{label}</div>
        <div className="info-row__value">{value}</div>
      </div>
    </div>
  )
}
