// Демонстрационные данные пользователя и его продуктов.

export const user = {
  name: 'Анна Смирнова',
  firstName: 'Анна',
  lastName: 'Смирнова',
  email: 'anna.smirnova@example.com',
  phone: '+7 (900) 123-45-67',
  birthDate: '14.05.1992',
  city: 'Москва',
  since: '2019',
  customerLevel: 'Премиальный клиент',
}

export const userProducts = [
  {
    id: 'up-1',
    name: 'Дебетовая карта «Универсальная»',
    type: 'Карта',
    status: 'active',
    statusLabel: 'Активна',
    detail: '•• 4821',
    balance: '84 320,50 ₽',
  },
  {
    id: 'up-2',
    name: 'Накопительный счёт «Копилка»',
    type: 'Счёт',
    status: 'active',
    statusLabel: 'Активен',
    detail: '•• 1094',
    balance: '312 000,00 ₽',
  },
  {
    id: 'up-3',
    name: 'Вклад «Надёжный»',
    type: 'Вклад',
    status: 'active',
    statusLabel: 'Активен',
    detail: 'до 12.09.2026',
    balance: '500 000,00 ₽',
  },
  {
    id: 'up-4',
    name: 'Кредитная карта «Возможность»',
    type: 'Карта',
    status: 'review',
    statusLabel: 'На рассмотрении',
    detail: 'заявка № 205 118',
    balance: '—',
  },
  {
    id: 'up-5',
    name: 'Кредит наличными',
    type: 'Кредит',
    status: 'closed',
    statusLabel: 'Закрыт',
    detail: 'договор № 118-К',
    balance: '0 ₽',
  },
]

export const userOperations = [
  { id: 'op-1', title: 'Кофейня «Зерно»', category: 'Кафе', date: '11 декабря', amount: '-420 ₽' },
  { id: 'op-2', title: 'Перевод от М. Иванова', category: 'Переводы', date: '10 декабря', amount: '+5 000 ₽' },
  { id: 'op-3', title: 'Магазин «Пятый континент»', category: 'Супермаркеты', date: '10 декабря', amount: '-2 187 ₽' },
  { id: 'op-4', title: 'Проценты по накопительному счёту', category: 'Проценты', date: '9 декабря', amount: '+4 263,70 ₽' },
  { id: 'op-5', title: 'Оплата мобильной связи', category: 'Связь', date: '8 декабря', amount: '-650 ₽' },
]
