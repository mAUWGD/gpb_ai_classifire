import { useState } from 'react'

export function SignInPage({ onSignIn, onSignUp, sessionError }) {
  const [registering, setRegistering] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function submit(event) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    if (registering && form.get('password') !== form.get('confirmation')) {
      setError('Пароли не совпадают.')
      return
    }
    setPending(true)
    setError('')
    try {
      if (registering) {
        await onSignUp(form.get('name').trim(), form.get('email').trim(), form.get('password'))
      } else {
        await onSignIn(form.get('clientId').trim(), form.get('password'))
      }
    } catch (failure) {
      setError(failure.message)
      setPending(false)
    }
  }

  return (
    <main className="sign-in">
      <form className="sign-in__form" onSubmit={submit} key={registering ? 'register' : 'login'}>
        <img src="/Gazprombank.svg.png" alt="Газпромбанк" width="164" />
        <h1>{registering ? 'Регистрация клиента' : 'Вход в личный кабинет'}</h1>
        {registering ? <>
          <label>
            Имя и фамилия
            <input name="name" autoComplete="name" minLength={2} maxLength={80} required />
          </label>
          <label>
            Email
            <input name="email" type="email" autoComplete="email" maxLength={254} required />
          </label>
        </> : <label>
          ID клиента или email
          <input name="clientId" autoComplete="username" defaultValue="CLI-237683" maxLength={254} required />
        </label>}
        <label>
          Пароль
          <input name="password" type="password" autoComplete={registering ? 'new-password' : 'current-password'}
            minLength={registering ? 12 : 1} maxLength={256} required />
          {registering && <span className="sign-in__hint">Не менее 12 символов</span>}
        </label>
        {registering && <label>
          Повторите пароль
          <input name="confirmation" type="password" autoComplete="new-password" minLength={12} maxLength={256} required />
        </label>}
        {(error || (!registering && sessionError)) && <p className="sign-in__error" role="alert">{error || sessionError}</p>}
        <button type="submit" disabled={pending}>{registering ? (pending ? 'Создаём аккаунт…' : 'Зарегистрироваться') : (pending ? 'Входим…' : 'Войти')}</button>
        <button type="button" className="sign-in__switch" disabled={pending} onClick={() => {
          setError('')
          setRegistering((value) => !value)
        }}>{registering ? 'Уже есть аккаунт? Войти' : 'Создать аккаунт'}</button>
      </form>
    </main>
  )
}
