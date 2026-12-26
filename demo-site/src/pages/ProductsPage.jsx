import { ArrowLeft, ArrowRight } from 'lucide-react'
import { categories, getProductsByCategory } from '../data/products.js'
import { Icon } from '../components/Icon.jsx'

export function ProductsPage({ onOpenProduct }) {
  return (
    <div>
      <div className="grid-cards">
        {categories.map((category) => (
            <button
              key={category.id}
              className="tile"
              onClick={() => onOpenProduct(`category/${category.id}`)}
            >
              <span className="tile__icon tile-icon-soft">
                <Icon name={category.icon} size={22} />
              </span>
              <span className="tile__name">{category.name}</span>
              <span className="tile__footer">
                Перейти <ArrowRight size={16} />
              </span>
            </button>
        ))}
      </div>
    </div>
  )
}

export function CategoryPage({ categoryId, onOpenProduct, onBack }) {
  const category = categories.find((c) => c.id === categoryId)
  if (!category) {
    return <NotFoundPage onBack={onBack} />
  }
  const items = getProductsByCategory(categoryId)

  return (
    <div>
      <button className="btn btn--secondary btn--sm" onClick={onBack} style={{ marginBottom: 18 }}>
        <ArrowLeft size={16} /> Назад
      </button>

      <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 8 }}>
        <span className="tile__icon tile-icon-soft">
          <Icon name={category.icon} size={22} />
        </span>
        <h1 className="page-title" style={{ marginBottom: 0 }}>
          {category.name}
        </h1>
      </div>
      <div className="grid-cards">
        {items.map((product) => (
          <button
            key={product.id}
            className="tile"
            onClick={() => onOpenProduct(`product/${product.id}`)}
          >
            <span className="tile__name">{product.name}</span>
            <span className="tile__footer">
              Подробнее <ArrowRight size={16} />
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}

export function NotFoundPage({ onBack }) {
  return (
    <div className="card card--pad-lg" style={{ textAlign: 'center' }}>
      <h2 style={{ marginBottom: 8 }}>Раздел не найден</h2>
      <p style={{ color: 'var(--text-secondary)', marginBottom: 20 }}>
        Возможно, страница была перемещена. Вернитесь на главную или в продукты банка.
      </p>
      <button className="btn btn--primary" onClick={onBack}>
        <ArrowLeft size={18} /> Назад
      </button>
    </div>
  )
}
