import { useState } from 'react'
import {
  ChevronRight,
  Eye,
  EyeOff,
  Gift,
  MessageSquare,
  MoreVertical,
  Plus,
  Send,
  Smartphone,
  Wallet,
} from 'lucide-react'

const accountTabs = [
  { id: 'cards', label: 'Карты' },
  { id: 'deposits', label: 'Вклады и счета' },
  { id: 'credits', label: 'Кредиты' },
]

export function HomePage({ onNavigate, session }) {
  const [activeTab, setActiveTab] = useState('cards')
  const [balanceVisible, setBalanceVisible] = useState(true)
  if (session.email) {
    return (
      <div className="home-showcase">
        <div className="home-showcase__blue">
          <div className="home-phone">
            <div className="home-phone__toolbar">
              <button className="home-phone__profile-btn" onClick={() => onNavigate('profile')}>Мой профиль</button>
              <button className="home-phone__icon-button" onClick={() => onNavigate('chat')} aria-label="Чат поддержки">
                <MessageSquare size={22} />
              </button>
            </div>
            <section className="home-product-card home-product-card--empty">
              <div className="home-empty-icon"><Wallet size={26} /></div>
              <strong>Здравствуйте, {session.name}!</strong>
              <span>У вас пока нет открытых продуктов</span>
              <button onClick={() => onNavigate('products')}>Каталог продуктов <ChevronRight size={16} /></button>
            </section>
            <div className="home-pill-actions">
              <button onClick={() => onNavigate('chat')}><MessageSquare size={17} /> Чат поддержки</button>
            </div>
          </div>
        </div>
      </div>
    )
  }
  return (
    <div className="home-showcase">
      <div className="home-showcase__blue">
        <div className="home-phone">
          <div className="home-phone__toolbar">
            <button className="home-phone__profile-btn" onClick={() => onNavigate('profile')}>Мой профиль</button>
            <div className="home-phone__toolbar-actions">
              <button
                className="home-phone__icon-button"
                onClick={() => setBalanceVisible((visible) => !visible)}
                aria-label={balanceVisible ? 'Скрыть баланс' : 'Показать баланс'}
              >
                {balanceVisible ? <Eye size={22} /> : <EyeOff size={22} />}
              </button>
              <button className="home-phone__icon-button" onClick={() => onNavigate('chat')} aria-label="Чат поддержки">
                <MessageSquare size={22} />
              </button>
            </div>
          </div>

          <div className="home-phone__tabs" role="tablist" aria-label="Продукты">
            {accountTabs.map((tab) => (
              <button
                key={tab.id}
                className={`home-phone__tab${activeTab === tab.id ? ' home-phone__tab--active' : ''}`}
                onClick={() => setActiveTab(tab.id)}
                role="tab"
                aria-selected={activeTab === tab.id}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {activeTab === 'cards' && (
            <>
              <section className="home-product-card">
                <div className="home-product-card__head">
                  <div className="mir-card"><span>МИР</span><b>7</b></div>
                  <span className="home-product-card__name">Дебетовая карта · 1345</span>
                  <button className="home-product-card__more" onClick={() => onNavigate('history')} aria-label="История операций">
                    <MoreVertical size={20} />
                  </button>
                </div>
                <div className="home-product-card__balance">
                  {balanceVisible ? '64 720 ₽' : '•••••• ₽'}
                </div>
                <div className="home-product-card__actions">
                  <button onClick={() => onNavigate('transfers')}><Plus size={17} /> Пополнить</button>
                  <button onClick={() => onNavigate('transfers')}><Send size={17} /> Перевести</button>
                </div>
              </section>

              <div className="home-pill-actions">
                <button onClick={() => onNavigate('products')}><Plus size={17} /> Открыть продукт</button>
                <button onClick={() => onNavigate('transfers')}><Smartphone size={17} /> Оплата телефоном</button>
              </div>

              <div className="home-promo-grid">
                <button className="home-promo home-promo--cashback" onClick={() => onNavigate('products')}>
                  <span className="home-promo__close">×</span>
                  <strong>Новый кешбэк</strong>
                  <span>И скидки<br />от партнёров</span>
                  <span className="home-promo__art home-promo__art--cup"><Gift size={28} /></span>
                </button>
                <button className="home-promo home-promo--friend" onClick={() => onNavigate('chat')}>
                  <span className="home-promo__close">×</span>
                  <strong>Приведи друга</strong>
                  <span>и получи<br />подарок</span>
                  <span className="home-promo__art home-promo__art--gift"><Gift size={34} /></span>
                </button>
              </div>
            </>
          )}

          {activeTab === 'deposits' && (
            <section className="home-product-card home-product-card--empty">
              <div className="home-empty-icon"><Wallet size={26} /></div>
              <strong>Вклады и счета</strong>
              <span>У вас 812 000 ₽ накоплений</span>
              <button onClick={() => onNavigate('products')}>Открыть вклад <ChevronRight size={16} /></button>
            </section>
          )}

          {activeTab === 'credits' && (
            <section className="home-product-card home-product-card--empty">
              <div className="home-empty-icon"><Wallet size={26} /></div>
              <strong>Кредиты</strong>
              <span>Подберите подходящую программу</span>
              <button onClick={() => onNavigate('products')}>Смотреть кредиты <ChevronRight size={16} /></button>
            </section>
          )}
        </div>
      </div>
    </div>
  )
}
