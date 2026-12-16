type WebApp = {
  initData: string
  ready(): void
  expand(): void
  isVersionAtLeast(v: string): boolean
  setHeaderColor(color: string): void
  setBackgroundColor(color: string): void
  openLink(url: string): void
  HapticFeedback?: { selectionChanged(): void }
}
declare global {
  interface Window {
    Telegram?: { WebApp: WebApp }
  }
}
export const tg = window.Telegram?.WebApp
tg?.ready()
tg?.expand()
if (tg?.isVersionAtLeast('6.9')) {
  tg.setHeaderColor('#0c1016')
  tg.setBackgroundColor('#0c1016')
}

export type City = { id: string; label: string; name: string }
export type ProxyInfo = { address: string; ms: number }
export type Place = {
  id: string
  name: string
  phone: string
  address: string
  map: string
  google: string
  route: string
  email: string
  hours: string
  source: string
  site: string
  status: string
}
export type Job = {
  id: string
  city: string
  state: string
  count: number
  total: number
  checked: number
  missing: number
  unknown: number
  catalogs: string[]
  rows: Place[]
  error: string
  undelivered: string[]
  query: { limit: number; category: string; niche: string; deep: boolean; only_missing: boolean }
}
export type Profile = {
  maximum: number
  autocomplete: boolean
  working: ProxyInfo[]
  job: Job | null
  overture: boolean
}
const base = import.meta.env.VITE_API_URL?.replace(/\/+$/, '')
export const offline = !tg?.initData
  ? 'Для автоматического поиска и выгрузки откройте приложение через /start в Telegram.'
  : !base
    ? 'В сборке не задан VITE_API_URL.'
    : ''

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message)
  }
}
export async function api<T>(path: string, data?: unknown, method?: string): Promise<T> {
  if (offline) throw new ApiError(offline, 401)
  let response: Response
  try {
    response = await fetch(base + '/api/' + path, {
      method: method || (data === undefined ? 'GET' : 'POST'),
      headers: {
        Authorization: 'tma ' + tg!.initData,
        ...(data !== undefined ? { 'Content-Type': 'application/json' } : {}),
      },
      body: data === undefined ? undefined : JSON.stringify(data),
      signal: AbortSignal.timeout(path === 'proxies' ? 770000 : 100000),
    })
  } catch {
    throw new ApiError('Нет связи с сервером. Проверьте подключение и повторите попытку.', 0)
  }
  const value = await response.json().catch(() => null)
  if (!response.ok || !value)
    throw new ApiError(value?.detail || 'Сервер запускается или временно недоступен.', response.status)
  return value
}
