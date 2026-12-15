import { useState } from 'react'
import { Upload, ShieldCheck, Trash2, LoaderCircle, Check, Globe2 } from 'lucide-react'
import { api, type ProxyInfo } from './api'

export type Options = { threads: number; delay: number; proxy: boolean }
type Props = {
  options: Options
  change: (o: Options) => void
  working: ProxyInfo[]
  setWorking: (p: ProxyInfo[]) => void
  busy: boolean
  checking: boolean
  setChecking: (v: boolean) => void
}

export function Settings({ options, change, working, setWorking, busy, checking, setChecking }: Props) {
  const [lines, setLines] = useState('')
  const [message, setMessage] = useState('')
  const disabled = busy || checking
  async function check(clear = false) {
    const list = lines
      .split(/\r?\n/)
      .map((x) => x.trim())
      .filter(Boolean)
    if (!clear && (!list.length || list.length > 100)) return setMessage('Добавьте от 1 до 100 строк.')
    setChecking(true)
    setMessage('')
    try {
      if (clear) {
        await api('proxies', undefined, 'DELETE')
        setWorking([])
        change({ ...options, proxy: false })
      } else {
        const result = await api<{ working: ProxyInfo[]; failed: number }>('proxies', {
          lines: list,
          threads: options.threads,
        })
        setWorking(result.working)
        change({ ...options, proxy: !!result.working.length })
        setMessage('Работают: ' + result.working.length + ' · Отклонено: ' + result.failed)
      }
      setLines('')
    } catch (e) {
      setMessage((e as Error).message)
    } finally {
      setChecking(false)
    }
  }
  return (
    <section className="panel settings">
      <div className="ranges grid gap-6 sm:grid-cols-2">
        {(['threads', 'delay'] as const).map((key) => (
          <label key={key}>
            <span className="row">
              {key === 'threads' ? 'Потоки' : 'Задержка запросов'}
              <b>
                {options[key]}
                {key === 'delay' ? ' с' : ''}
              </b>
            </span>
            <input
              type="range"
              min="1"
              max="10"
              value={options[key]}
              onChange={(e) => change({ ...options, [key]: +e.target.value })}
            />
          </label>
        ))}
      </div>
      <p className="muted">
        Потоки проверяют прокси и компании параллельно. Пауза между обращениями к DuckDuckGo общая для
        всех потоков.
      </p>
      <hr />
      <div className="row">
        <h2>Список прокси</h2>
        <label className="link">
          <Upload size={16} /> Загрузить .txt
          <input
            type="file"
            accept=".txt,text/plain"
            className="sr-only"
            disabled={disabled}
            onChange={async (e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (!file) return
              if (file.size > 48000) return setMessage('Размер файла — до 48 КБ.')
              try {
                setLines(await file.text())
              } catch {
                setMessage('Не удалось прочитать файл.')
              }
            }}
          />
        </label>
      </div>
      <textarea
        placeholder={'http://ip:port\nhttp://user:pass@ip:port\nsocks5://ip:port'}
        rows={5}
        maxLength={48000}
        spellCheck={false}
        autoComplete="off"
        disabled={disabled}
        aria-label="Список прокси"
        value={lines}
        onChange={(e) => setLines(e.target.value)}
      />
      <p className="muted">
        До 100 публичных IPv4-адресов, по одному в строке. Проверка заменит список. Пароли хранятся
        только в памяти сервера до очистки или перезапуска.
      </p>
      <button className="primary" disabled={disabled} onClick={() => check()}>
        {checking ? <LoaderCircle className="animate-spin" /> : <ShieldCheck />}
        {checking ? 'Проверяем…' : 'Проверить прокси'}
      </button>
      {message && <p role="status">{message}</p>}
      {busy && <p className="muted">Изменить прокси можно после завершения поиска.</p>}
      {!!working.length && (
        <>
          <hr />
          <button
            className="row w-full"
            role="switch"
            aria-checked={options.proxy}
            onClick={() => change({ ...options, proxy: !options.proxy })}
          >
            Ротация для DuckDuckGo <span className="switch" />
          </button>
          <div className="proxylist">
            {working.map((p, i) => (
              <div className="row" key={i}>
                <span className="flex items-center gap-2">
                  <Globe2 size={16} />
                  {p.address}
                </span>
                <b>
                  <Check size={14} />
                  {p.ms} мс
                </b>
              </div>
            ))}
          </div>
          <button className="link danger" disabled={disabled} onClick={() => check(true)}>
            <Trash2 size={16} /> Очистить список
          </button>
        </>
      )}
    </section>
  )
}
