import axios from 'axios'

const baseURL = (import.meta.env.VITE_API_URL || 'http://localhost:8000/api').replace(/\/$/, '')
export const api = axios.create({ baseURL, timeout: 120000 })
api.interceptors.request.use(config => {
  const token = localStorage.getItem('planora_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})
api.interceptors.response.use(response => response, error => {
  if (error.response?.status === 401) {
    localStorage.removeItem('planora_token')
    localStorage.removeItem('planora_user')
    window.dispatchEvent(new Event('planora:unauthorized'))
  }
  const detail = error.response?.data?.detail
  error.userMessage = typeof detail === 'string' ? detail : error.message || 'Something went wrong'
  return Promise.reject(error)
})

export async function downloadReport(kind) {
  const response = await api.get(`/reports/export.${kind}`, { responseType: 'blob' })
  const url = URL.createObjectURL(response.data)
  const a = document.createElement('a'); a.href = url; a.download = `planora-report.${kind}`; a.click()
  URL.revokeObjectURL(url)
}

