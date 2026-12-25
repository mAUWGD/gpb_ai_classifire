import { useState } from 'react'
import { Icon } from './Icon.jsx'

const navItems = [
  { id: 'home', label: 'Главная', icon: 'Home' },
  { id: 'transfers', label: 'Платежи', icon: 'ArrowLeftRight' },
  { id: 'products', label: 'Для меня', icon: 'User' },
  { id: 'history', label: 'История', icon: 'History' },
]

const mobileNavItems = navItems

function Brand() {
  return (
    <div className="sidebar__brand">
      <img className="brand-logo" src="/Gazprombank.svg.png" alt="Газпромбанк" />
    </div>
  )
}

export function Layout({ page, onNavigate, onSignOut, registered, children }) {
  const navigate = onNavigate
  const [signingOut, setSigningOut] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  async function handleSignOut() {
    setSigningOut(true)
    setLogoutError('')
    try {
      await onSignOut()
    } catch (failure) {
      setLogoutError(failure.message)
      setSigningOut(false)
    }
  }

  const isChat = page === 'chat'

  return (
    <div className={`app${isChat ? ' app--chat' : ''}`}>
      {!isChat && (
        <aside className="sidebar">
          <Brand />

          <nav className="nav">
            {navItems.map((item) => (
              <button
                key={item.id}
                className={`nav__item${page === item.id ? ' nav__item--active' : ''}`}
                onClick={() => navigate(item.id)}
              >
                <Icon name={item.icon} size={20} />
                {item.label}
              </button>
            ))}
          </nav>
        </aside>
      )}

      <div className="main">
        {!isChat && (
          <header className="topbar">
            <img className="topbar__logo" src="/Gazprombank.svg.png" alt="Газпромбанк" />
            <div className="topbar__account">
              {logoutError && <span role="alert">{logoutError}</span>}
              <span className="topbar__demo">{registered ? 'Личный кабинет' : 'Демо'}</span>
              <button className="account-logout" onClick={handleSignOut} disabled={signingOut}>
                Выйти
              </button>
            </div>
          </header>
        )}
        <main className="content">{children}</main>
      </div>

      {!isChat && (
        <nav className="mobile-nav" aria-label="Основная навигация">
        {mobileNavItems.map((item) => (
          <button
            key={`${item.id}-${item.label}`}
            className={`mobile-nav__item${page === item.id ? ' mobile-nav__item--active' : ''}`}
            onClick={() => navigate(item.id)}
          >
            <Icon name={item.icon} size={19} />
            <span>{item.label}</span>
          </button>
        ))}
        </nav>
      )}
    </div>
  )
}
