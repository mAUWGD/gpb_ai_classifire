import { useState } from 'react'
import { ArrowLeft, Check, Info } from 'lucide-react'
import { getProduct, getCategory } from '../data/products.js'
import { NotFoundPage } from './ProductsPage.jsx'

export function ProductDetailPage({ productId, onBack }) {
  const product = getProduct(productId)
  const [opened, setOpened] = useState(false)

  if (!product) {
    return <NotFoundPage onBack={onBack} />
  }

  const category = getCategory(product.categoryId)

  return (
    <div>
      <button className="btn btn--secondary btn--sm" onClick={onBack} style={{ marginBottom: 18 }}>
        <ArrowLeft size={16} /> Назад
      </button>

      <div className="card card--pad-lg" style={{ maxWidth: 760, margin: '0 auto' }}>
        <div style={{ color: 'var(--primary-strong)', fontWeight: 600, fontSize: 14, marginBottom: 10 }}>
          {category ? category.name : ''}
        </div>
        <h1 className="page-title" style={{ marginBottom: 6 }}>
          {product.name}
        </h1>
        <p className="page-subtitle" style={{ marginBottom: 18 }}>
          {product.tagline}
        </p>

        <p style={{ color: 'var(--text-secondary)', lineHeight: 1.6, marginBottom: 20 }}>
          {product.description}
        </p>

        <div className="terms-grid">
          {product.terms.map((term) => (
            <div key={term.label} className="term">
              <div className="term__label">{term.label}</div>
              <div className="term__value">{term.value}</div>
            </div>
          ))}
        </div>

        <h2 className="section-title" style={{ marginTop: 24 }}>
          Что входит
        </h2>
        <ul className="feature-list">
          {product.features.map((feature) => (
            <li key={feature}>
              <Check size={18} /> <span>{feature}</span>
            </li>
          ))}
        </ul>

        {opened && (
          <div className="open-note">
            <Info size={18} />
            <span>
              Заявка на «{product.name}» принята. Это демонстрационный прототип: реальное
              оформление не выполняется. Менеджер свяжется с вами в чате поддержки.
            </span>
          </div>
        )}

        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 24 }}>
          <button className="btn btn--primary" onClick={() => setOpened(true)}>
            Открыть продукт
          </button>
        </div>
      </div>
    </div>
  )
}
