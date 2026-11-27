import { createContext, useContext, useEffect, useState } from 'react'
import { api } from '../services/api'

const AuthContext = createContext(null)
export const useAuth = () => useContext(AuthContext)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(() => {
    try { return JSON.parse(localStorage.getItem('planora_user') || 'null') } catch { return null }
  })
  const [loading, setLoading] = useState(Boolean(localStorage.getItem('planora_token')))
  useEffect(() => {
    const unauthorized = () => { setUser(null); setLoading(false) }
    window.addEventListener('planora:unauthorized', unauthorized)
    if (localStorage.getItem('planora_token')) api.get('/auth/me').then(r => { setUser(r.data); localStorage.setItem('planora_user', JSON.stringify(r.data)) }).catch(() => setUser(null)).finally(() => setLoading(false))
    return () => window.removeEventListener('planora:unauthorized', unauthorized)
  }, [])
  const authenticate = async (endpoint, values) => {
    const { data } = await api.post(endpoint, values)
    localStorage.setItem('planora_token', data.access_token); localStorage.setItem('planora_user', JSON.stringify(data.user)); setUser(data.user)
    return data.user
  }
  const value = {
    user, loading,
    login: values => authenticate('/auth/login', values),
    register: values => authenticate('/auth/register', values),
    logout: () => { localStorage.removeItem('planora_token'); localStorage.removeItem('planora_user'); setUser(null) },
    updateUser: next => { setUser(next); localStorage.setItem('planora_user', JSON.stringify(next)) },
  }
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

