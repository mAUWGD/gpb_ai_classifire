import { useState } from 'react'

export function SignInPage({ onSignIn, sessionError }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function submit(event) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setPending(true)
    setError('')
    try {
      await onSignIn(form.get('clientId').trim(), form.get('password'))
    } catch (failure) {
      setError(failure.message)
      setPending(false)
    }
  }

  return (
    <main className="sign-in">
      <form className="sign-in__form" onSubmit={submit}>
        <img src="/Gazprombank.svg.png" alt="Газпромбанк" width="164" />
        <h1>Вход в личный кабинет</h1>
        <label>
          ID клиента
          <input name="clientId" autoComplete="username" defaultValue="CLI-237683" maxLength={32} required />
        </label>
        <label>
          Пароль
          <input name="password" type="password" autoComplete="current-password" maxLength={256} required />
        </label>
        {(error || sessionError) && <p className="sign-in__error" role="alert">{error || sessionError}</p>}
        <button type="submit" disabled={pending}>{pending ? 'Входим…' : 'Войти'}</button>
      </form>
    </main>
  )
}
