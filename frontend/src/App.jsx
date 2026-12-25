import { useEffect, useState } from 'react'
import { Layout } from './components/Layout.jsx'
import { HomePage } from './pages/HomePage.jsx'
import { ProductsPage, CategoryPage } from './pages/ProductsPage.jsx'
import { ProductDetailPage } from './pages/ProductDetailPage.jsx'
import { ProfilePage } from './pages/ProfilePage.jsx'
import { ChatPage } from './pages/ChatPage.jsx'
import { TransfersPage } from './pages/TransfersPage.jsx'
import { getProduct } from './data/products.js'
import { getSession, login, logout, register } from './data/supportApi.js'
import { OperatorPage } from './pages/OperatorPage.jsx'
import { SignInPage } from './pages/SignInPage.jsx'
import './App.css'

const validPages = ['home', 'products', 'profile', 'history', 'chat', 'transfers']

export default function App() {
  return /^\/operator\/?$/.test(window.location.pathname) ? <OperatorPage /> : <ClientApp />
}

function ClientApp() {
  const [session, setSession] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const expire = () => {
      setSession(null)
      setError('Сессия завершилась. Войдите снова.')
    }
    window.addEventListener('support-session-expired', expire)
    getSession(controller.signal)
      .then(setSession)
      .catch((failure) => {
        if (!controller.signal.aborted && failure.status !== 401) setError(failure.message)
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => {
      controller.abort()
      window.removeEventListener('support-session-expired', expire)
    }
  }, [])

  async function signIn(clientId, password) {
    const authenticated = await login(clientId, password)
    setError('')
    setSession(authenticated)
  }

  async function signOut() {
    await logout()
    setSession(null)
    setError('')
  }

  async function signUp(name, email, password) {
    const authenticated = await register(name, email, password)
    setError('')
    setSession(authenticated)
  }

  if (loading) return <div className="sign-in" role="status">Проверяем сессию…</div>
  if (!session) return <SignInPage onSignIn={signIn} onSignUp={signUp} sessionError={error} />
  return <Account key={session.client_id} session={session} onSignOut={signOut} />
}

function Account({ session, onSignOut }) {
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
    <Layout page={page} onNavigate={navigate} onSignOut={onSignOut} registered={Boolean(session.email)}>
      {page === 'home' && <HomePage onNavigate={navigate} session={session} />}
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
      {(page === 'profile' || page === 'history') && <ProfilePage onNavigate={navigate} historyView={page === 'history'} session={session} />}
      {page === 'chat' && <ChatPage onNavigate={navigate} session={session} />}
      {page === 'transfers' && <TransfersPage registered={Boolean(session.email)} onNavigate={navigate} />}
      {!validPages.includes(page) && <HomePage onNavigate={navigate} session={session} />}
    </Layout>
  )
}
