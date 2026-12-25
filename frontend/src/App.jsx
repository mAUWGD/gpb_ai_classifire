import { useEffect, useState } from 'react'
import { Layout } from './components/Layout.jsx'
import { HomePage } from './pages/HomePage.jsx'
import { ProductsPage, CategoryPage } from './pages/ProductsPage.jsx'
import { ProductDetailPage } from './pages/ProductDetailPage.jsx'
import { ProfilePage } from './pages/ProfilePage.jsx'
import { ChatPage } from './pages/ChatPage.jsx'
import { TransfersPage } from './pages/TransfersPage.jsx'
import { getProduct } from './data/products.js'
import './App.css'

const validPages = ['home', 'products', 'profile', 'history', 'chat', 'transfers']

export default function App() {
  const [page, setPage] = useState('home')
  const [section, setSection] = useState(null)

  const navigate = (id) => {
    setPage(id)
    setSection(null)
  }

  const openSection = (value) => {
    setPage('products')
    setSection(value)
  }

  useEffect(() => {
    window.scrollTo({ top: 0 })
  }, [page, section])

  const backToCategories = () => setSection(null)
  const backFromProduct = () => {
    const product = getProduct(section.slice('product/'.length))
    setSection(product ? `category/${product.categoryId}` : null)
  }

  return (
    <Layout page={page} onNavigate={navigate}>
      {page === 'home' && <HomePage onNavigate={navigate} />}
      {page === 'products' && !section && (
        <ProductsPage onOpenProduct={openSection} />
      )}
      {page === 'products' && section?.startsWith('category/') && (
        <CategoryPage
          categoryId={section.slice('category/'.length)}
          onOpenProduct={openSection}
          onBack={backToCategories}
        />
      )}
      {page === 'products' && section?.startsWith('product/') && (
        <ProductDetailPage
          productId={section.slice('product/'.length)}
          onBack={backFromProduct}
        />
      )}
      {(page === 'profile' || page === 'history') && <ProfilePage onNavigate={navigate} historyView={page === 'history'} />}
      {page === 'chat' && <ChatPage onNavigate={navigate} />}
      {page === 'transfers' && <TransfersPage />}
      {!validPages.includes(page) && <HomePage onNavigate={navigate} />}
    </Layout>
  )
}
