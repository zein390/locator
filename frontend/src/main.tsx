import { useEffect, useRef, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import {
  ArrowRight,
  ArrowLeft,
  CarFront,
  Check,
  Coffee,
  Dumbbell,
  Globe,
  LoaderCircle,
  MapPin,
  MapPinned,
  Navigation,
  Phone,
  Plus,
  Radar,
  Search,
  Scissors,
  Settings2,
  ShoppingBag,
  Square,
  Stethoscope,
  Utensils,
  X,
  Zap,
  Send,
  ScanSearch,
} from 'lucide-react'
import '@fontsource-variable/manrope'
import './style.css'
import { api, ApiError, offline, tg, type City, type Job, type Profile, type ProxyInfo } from './api'
import { Settings, type Options } from './Settings'
import { MapArt } from './MapArt'

const categories = [
  ['cafe', 'Кафе', Coffee],
  ['restaurant', 'Рестораны', Utensils],
  ['car', 'Автосервисы', CarFront],
  ['beauty', 'Салоны красоты', Scissors],
  ['dentist', 'Стоматологии', Stethoscope],
  ['shop', 'Магазины', ShoppingBag],
  ['fitness', 'Фитнес', Dumbbell],
  ['custom', 'Своя ниша', Plus],
] as const
const quick = ['Москва', 'Санкт-Петербург', 'Казань', 'Екатеринбург', 'Новосибирск']
const cities = [
  ...quick,
  ...'Краснодар|Уфа|Самара|Нижний Новгород|Пермь|Челябинск|Омск|Ростов-на-Дону|Волгоград|Сочи|Иркутск|Хабаровск|Тюмень|Владивосток|Воронеж|Саратов|Томск|Красноярск|Тула|Ярославль|Калининград|Севастополь|Рязань|Ставрополь|Курск|Набережные Челны|Астрахань|Барнаул|Ижевск|Махачкала|Оренбург|Минск|Алматы|Астана|Ташкент|Бишкек|Ереван|Тбилиси|Баку'.split(
    '|',
  ),
]
const labels: Record<string, string> = {
  loading: 'Получаем данные карты',
  search: 'Проверяем заведения',
  stopping: 'Останавливаем поиск',
  sending: 'Отправляем файлы',
  done: 'Поиск завершён',
  error: 'Поиск прерван',
  stopped: 'Поиск остановлен',
}
const active = (job: Job | null) =>
  !!job && ['loading', 'search', 'stopping', 'sending'].includes(job.state)

function MapLink({
  url,
  children,
  className = 'link',
}: {
  url: string
  children: ReactNode
  className?: string
}) {
  return (
    <a
      className={className}
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      onClick={(e) => {
        if (tg?.initData && tg.isVersionAtLeast('6.1')) {
          e.preventDefault()
          tg.openLink(url)
        }
      }}
    >
      {children}
    </a>
  )
}

function GoogleSearch({ city, category, niche }: { city: string; category: string; niche: string }) {
  const term =
    category === 'custom'
      ? niche.trim().replace(/^\w+=/, '').replaceAll('_', ' ')
      : categories.find((c) => c[0] === category)?.[1]
  const query = [term, city.trim()].filter(Boolean).join(', ')
  const link = 'https://www.google.com/maps/search/?' + new URLSearchParams({ api: '1', query })
  const label = (
    <>
      <MapPinned size={20} />
      Искать в Google Картах
    </>
  )
  return term && city.trim() ? (
    <MapLink className="secondary" url={link}>
      {label}
    </MapLink>
  ) : (
    <button className="secondary" disabled>
      {label}
    </button>
  )
}

function App() {
  const [settings, showSettings] = useState(false)
  const [options, setOptions] = useState<Options>({ threads: 3, delay: 3, proxy: false })
  const [working, setWorking] = useState<ProxyInfo[]>([])
  const [checking, setChecking] = useState(false)
  const [maximum, setMax] = useState(1000)
  const [autocomplete, setAuto] = useState(false)
  const [overture, setOverture] = useState(true)
  const [city, setCity] = useState<City | null>(null)
  const [text, setText] = useState('')
  const [focus, setFocus] = useState(false)
  const [choices, setChoices] = useState<City[]>([])
  const [finding, setFinding] = useState(false)
  const requestId = useRef(0)
  const [category, setCategory] = useState<string>('cafe')
  const [niche, setNiche] = useState('')
  const [limit, setLimit] = useState('50')
  const [manual, setManual] = useState(false)
  const [only, setOnly] = useState(true)
  const [deep, setDeep] = useState(false)
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [connected, setConnected] = useState(false)
  const [visible, setVisible] = useState(20)
  const busy = active(job)
  const suggestions =
    focus && text.trim() && !city && !choices.length && !finding
      ? cities.filter((c) => c.toLowerCase().startsWith(text.trim().toLowerCase())).slice(0, 5)
      : []

  function fail(e: unknown) {
    setError((e as Error).message)
  }
  async function connect() {
    setWaiting(true)
    setError('')
    try {
      const data = await api<Profile>('me')
      setMax(data.maximum)
      setAuto(data.autocomplete)
      setOverture(data.overture ?? true)
      setWorking(data.working)
      setOptions((prev) => ({ ...prev, proxy: !!data.working.length }))
      setJob(data.job)
      setConnected(true)
    } catch (e) {
      fail(e)
    } finally {
      setWaiting(false)
    }
  }
  useEffect(() => {
    if (!offline) void connect()
  }, [])
  useEffect(() => {
    if (!job || (!busy && job.rows.length >= job.count)) return
    let cancelled = false
    let timer: number
    async function poll(current: Job) {
      try {
        const next = await api<Job>('jobs/' + current.id + '?offset=' + current.rows.length)
        if (cancelled) return
        setError('')
        setJob({ ...next, rows: [...current.rows, ...next.rows] })
      } catch (e) {
        if (cancelled) return
        fail(e)
        if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
          setConnected(false)
          setJob(null)
        } else timer = window.setTimeout(() => poll(current), 3500)
      }
    }
    timer = window.setTimeout(() => poll(job), job.count > job.rows.length ? 60 : 950)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [job, busy])

  function edit(value: string) {
    requestId.current++
    setFinding(false)
    setCity(null)
    setChoices([])
    setText(value)
    setError('')
  }
  function select(c: City) {
    edit(c.name)
    setFocus(false)
    setCity(c)
  }
  async function lookup(value: string, first = false, auto = false): Promise<City | null> {
    const name = value.trim()
    if (name.length < 2) {
      setError('Введите хотя бы два символа в названии города.')
      return null
    }
    const id = ++requestId.current
    setFinding(true)
    setError('')
    setFocus(false)
    try {
      const found = await api<City[]>('cities?q=' + encodeURIComponent(name))
      if (id !== requestId.current) return null
      if (!found.length) {
        setError('Город не найден. Уточните название.')
        return null
      }
      if (!auto && (first || found.length === 1)) {
        select(found[0])
        return found[0]
      }
      setChoices(found)
    } catch (e) {
      if (id === requestId.current) fail(e)
    } finally {
      if (id === requestId.current) setFinding(false)
    }
    return null
  }
  useEffect(() => {
    if (!autocomplete || city || !focus || text.trim().length < 3) return
    const timer = setTimeout(() => lookup(text, false, true), 600)
    return () => clearTimeout(timer)
  }, [autocomplete, text, city, focus])
  async function start() {
    setError('')
    if (!connected) return void connect()
    if (!Number.isInteger(+limit) || +limit < 1 || +limit > maximum)
      return setError('Укажите лимит от 1 до ' + maximum + '.')
    if (
      category === 'custom' &&
      !/^[\p{L}\d_ -]{2,60}$|^(shop|amenity|office|craft|leisure|healthcare|sport|tourism)=[a-z0-9_]{1,40}$/u.test(
        niche.trim(),
      )
    )
      return setError('Введите слово из названия или тег вида shop=bakery.')
    setWaiting(true)
    try {
      const selected = city || (await lookup(text, quick.includes(text)))
      if (!selected) {
        window.scrollTo({ top: 0, behavior: 'smooth' })
        return
      }
      const result = await api<Job>('jobs', {
        city: selected.id,
        category,
        niche: category === 'custom' ? niche.trim() : '',
        limit: +limit,
        only_missing: only,
        deep,
        ...options,
      })
      setVisible(20)
      setJob(result)
      window.scrollTo(0, 0)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) await connect()
      else {
        if (e instanceof ApiError && e.status === 422) setCity(null)
        fail(e)
      }
    } finally {
      setWaiting(false)
    }
  }
  async function action(kind: 'stop' | 'retry') {
    if (!job) return
    setWaiting(true)
    try {
      const next = await api<Job>('jobs/' + job.id + '/' + kind, {})
      if (kind === 'retry') setJob({ ...next, rows: job.rows })
      setError('')
    } catch (e) {
      fail(e)
    } finally {
      setWaiting(false)
    }
  }
  const title = settings ? 'Настройки' : job ? labels[job.state] : 'Поиск заведений'
  return (
    <main>
      <header className="row">
        <div className="logo">
          <span>
            <Radar size={24} />
          </span>
          Локатор
        </div>
        <nav aria-label="Разделы">
          <button aria-pressed={!settings} onClick={() => showSettings(false)}>
            <Search />
            {job ? 'Результаты' : 'Поиск'}
          </button>
          <button
            aria-pressed={settings}
            aria-label="Настройки парсера и прокси"
            onClick={() => showSettings(true)}
          >
            <Settings2 />
            <span>Настройки</span>
          </button>
        </nav>
      </header>
      <div className="hero">
        <MapArt />
        <div className="relative">
          <h1>{title}</h1>
          <p>
            {settings
              ? 'Параметры парсера и прокси'
              : job
                ? job.city +
                  ' · ' +
                  (job.query.niche || categories.find((c) => c[0] === job.query.category)?.[1]) +
                  ' · до ' +
                  job.query.limit
                : 'Найдите компании без собственного сайта'}
          </p>
        </div>
      </div>
      <div hidden={!settings}>
        <Settings
          {...{ options, working, setWorking, checking, setChecking }}
          change={setOptions}
          busy={busy || waiting}
        />
      </div>
      {!settings &&
        (job ? (
          <>
            <section className="panel results">
              <div className="row">
                <h2>
                  {job.checked} из {job.total || '…'} проверено
                </h2>
                <b>{job.missing} без сайта</b>
              </div>
              <progress
                value={
                  job.total
                    ? job.state === 'done'
                      ? 1
                      : Math.max(job.checked / job.total, job.count / job.query.limit)
                    : job.state === 'done'
                      ? 1
                      : undefined
                }
                max={1}
              />
              <p className="muted">
                В выборке: {job.count} из {job.query.limit}
                {!!job.catalogs?.length && ' · ' + job.catalogs.join(' + ')}
                {job.query.deep && ' · DuckDuckGo'}
              </p>
              {!!job.unknown && (
                <p className="notice">
                  DuckDuckGo не смог проверить {job.unknown} заведений.{' '}
                  {job.query.only_missing
                    ? 'Они исключены из выборки.'
                    : 'В таблице они отмечены отдельно.'}
                </p>
              )}
              {job.error && <p className="notice">{job.error}</p>}
              {!busy && !job.count && job.state === 'done' && (
                <p>Совпадений нет. Попробуйте другую категорию или отключите фильтр.</p>
              )}
              {busy ? (
                <button
                  disabled={waiting || !['search', 'loading'].includes(job.state)}
                  className="secondary danger"
                  onClick={() => action('stop')}
                >
                  <Square size={16} /> Остановить поиск
                </button>
              ) : (
                <>
                  {job.undelivered.length ? (
                    <button className="secondary" disabled={waiting} onClick={() => action('retry')}>
                      <Send size={17} /> Отправить повторно · {job.undelivered.join(', ')}
                    </button>
                  ) : (
                    (job.count > 0 || job.state === 'done') && (
                      <p className="success">
                        <Check size={18} /> Excel и CSV отправлены в Telegram
                      </p>
                    )
                  )}
                  <button
                    className="primary"
                    disabled={waiting}
                    onClick={() => {
                      setJob(null)
                      setError('')
                    }}
                  >
                    <ArrowLeft /> Новый поиск
                  </button>
                </>
              )}
              <GoogleSearch city={job.city} category={job.query.category} niche={job.query.niche} />
            </section>
            <div className="cards grid grid-cols-1 gap-3 sm:grid-cols-2">
              {job.rows.slice(0, visible).map((row) => {
                const number = row.phone.split(/[;,]/)[0].trim()
                const phone = number.replace(/[^\d+]/g, '')
                const email = row.email?.split(/[;,]/)[0].trim()
                return (
                  <article className="panel" key={row.id}>
                    <h2>{row.name}</h2>
                    <p>{row.address}</p>
                    {row.hours && <small>{row.hours}</small>}
                    <small>
                      {row.status}{' '}
                      {row.site && (
                        <a
                          className="underline"
                          href={row.site}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          {row.site}
                        </a>
                      )}
                    </small>
                    <small>
                      <a className="underline" href={row.map} target="_blank" rel="noopener noreferrer">
                        {row.source}
                      </a>
                    </small>
                    {email && (
                      <a className="link" href={'mailto:' + encodeURIComponent(email)}>
                        {email}
                      </a>
                    )}
                    <div className="mt-auto pt-2">
                      {phone ? (
                        <a className="link" href={'tel:' + phone}>
                          <Phone size={15} /> Позвонить · {number}
                        </a>
                      ) : (
                        <small>Нет телефона</small>
                      )}
                      <div className="flex flex-wrap gap-x-4 gap-y-2 pt-3">
                        <MapLink url={row.google}>
                          <MapPinned size={16} />
                          Google Карты
                        </MapLink>
                        <MapLink url={row.route}>
                          <Navigation size={16} />
                          Маршрут
                        </MapLink>
                      </div>
                    </div>
                  </article>
                )
              })}
            </div>
            {visible < job.rows.length && (
              <button className="secondary" onClick={() => setVisible(visible + 20)}>
                Показать ещё
              </button>
            )}
          </>
        ) : (
          <section className="panel searchform">
            <div>
              <label htmlFor="city">Город</label>
              <div className="citybox">
                <MapPin size={20} />
                <input
                  id="city"
                  autoComplete="off"
                  placeholder="Введите название города"
                  value={text}
                  maxLength={100}
                  onChange={(e) => {
                    edit(e.target.value)
                    setFocus(true)
                  }}
                  onFocus={() => setFocus(true)}
                  onBlur={() => setFocus(false)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void lookup(text)
                    if (e.key === 'Escape') {
                      setChoices([])
                      setFocus(false)
                    }
                  }}
                />
                {text && (
                  <button aria-label="Очистить город" onClick={() => edit('')}>
                    <X size={17} />
                  </button>
                )}
                <button aria-label="Найти город" disabled={finding} onClick={() => lookup(text)}>
                  {finding ? (
                    <LoaderCircle className="animate-spin" />
                  ) : city ? (
                    <Check className="accent" />
                  ) : (
                    <Search />
                  )}
                </button>
              </div>
              {(!!suggestions.length || !!choices.length) && (
                <div className="choices">
                  {suggestions.map((name) => (
                    <button
                      key={name}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => {
                        edit(name)
                        setFocus(false)
                      }}
                    >
                      {name}
                    </button>
                  ))}
                  {choices.map((c) => (
                    <button key={c.id} onClick={() => select(c)}>
                      {c.label}
                    </button>
                  ))}
                </div>
              )}
              {city && <small className="block mt-2">{city.label}</small>}
              <div className="quick">
                {quick.map((c) => (
                  <button
                    key={c}
                    aria-pressed={text === c}
                    onClick={() => {
                      edit(c)
                      setFocus(false)
                    }}
                  >
                    {c}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <h2>Категория</h2>
              <div className="cats grid grid-cols-2 sm:grid-cols-4">
                {categories.map(([id, label, Icon]) => (
                  <button key={id} aria-pressed={category === id} onClick={() => setCategory(id)}>
                    <Icon />
                    {label}
                  </button>
                ))}
              </div>
              {category === 'custom' && (
                <input
                  className="custom"
                  placeholder="Слово в названии или shop=bakery"
                  aria-label="Своя ниша"
                  maxLength={60}
                  value={niche}
                  onChange={(e) => setNiche(e.target.value)}
                />
              )}
            </div>
            <div>
              <h2>Лимит заведений</h2>
              <div className="limits">
                {[10, 50, 100, 300].map((n) => (
                  <button
                    key={n}
                    disabled={n > maximum}
                    onClick={() => {
                      setManual(false)
                      setLimit(String(n))
                    }}
                    aria-pressed={!manual && +limit === n}
                  >
                    {n}
                  </button>
                ))}
                <input
                  aria-label="Точный лимит"
                  inputMode="numeric"
                  placeholder="Свой"
                  maxLength={8}
                  value={manual ? limit : ''}
                  onChange={(e) => {
                    setManual(true)
                    setLimit(e.target.value.replace(/\D/g, ''))
                  }}
                />
              </div>
            </div>
            <div>
              <h2>Режим поиска</h2>
              <div className="modes grid grid-cols-2">
                <button aria-pressed={!deep} onClick={() => setDeep(false)}>
                  <Zap />
                  <span>
                    Быстрый<small>{overture ? 'Overture + OSM' : 'OpenStreetMap'}</small>
                  </span>
                </button>
                <button aria-pressed={deep} onClick={() => setDeep(true)}>
                  <Globe />
                  <span>
                    Глубокий<small>+ DuckDuckGo</small>
                  </span>
                </button>
              </div>
            </div>
            <button
              role="switch"
              aria-checked={only}
              onClick={() => setOnly(!only)}
              className="row w-full text-left"
            >
              <span>
                Только без сайта<small>Включая компании только с соцсетями</small>
              </span>
              <span className="switch" />
            </button>
            <div className="grid gap-3">
              <button
                className="primary"
                disabled={!!offline || waiting || finding || checking}
                onClick={start}
              >
                {waiting ? <LoaderCircle className="animate-spin" /> : <ScanSearch size={21} />}
                {waiting ? 'Подключение…' : !connected && !offline ? 'Подключиться' : 'Начать поиск'}
                <ArrowRight className="arrow" size={20} />
              </button>
              <GoogleSearch city={text} category={category} niche={niche} />
              <small className="text-center">
                Google Карты откроются отдельно. Фильтры и экспорт действуют для{' '}
                {overture ? 'Overture Maps и OpenStreetMap' : 'OpenStreetMap'}.
              </small>
            </div>
          </section>
        ))}
      {(error || offline) && (
        <p role="alert" className="notice">
          {error || offline}
        </p>
      )}
      <footer>
        <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">
          © OpenStreetMap contributors
        </a>{' '}
        · ODbL{' '}
        {overture && (
          <>
            {' '}
            ·{' '}
            <a href="https://docs.overturemaps.org/attribution/" target="_blank" rel="noreferrer">
              Overture Maps
            </a>
          </>
        )}
      </footer>
    </main>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
