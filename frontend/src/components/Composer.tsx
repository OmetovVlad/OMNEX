import { ArrowUp, ChevronDown, ChevronUp, FilePen, FileText, FolderOpen, Hand, ListChecks, Loader2, Monitor, Paperclip, Smartphone, Sparkles, Square, UsersRound, X, Zap } from '../lib/icons'
import { useTeamSize } from './DelegationTeam'
import { ComposerAddons } from './ComposerAddons'
import { Dropdown, MenuDivider, MenuItem } from './Dropdown'
import { FileBrowser } from './FileBrowser'
import { FolderPicker } from './FolderPicker'
import { accountLabel, AGENT_ENGINES, ENGINE_NAME, folderLabel, sessionFolder } from '../lib/sessions'
import { LimitsBadge } from './Limits'
import { CHIP, ModelPicker } from './ModelPicker'
import { useIsMobile } from './Sheet'
import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { fileSize, saveSessionFiles, sessionFiles, uploadFile, type Uploaded } from '../lib/files'
import { prepareImage, type Attachment } from '../lib/images'
import { agentMention } from '../lib/agent-defs'
import { usePcName } from '../lib/pc'
import { openWindow } from '../lib/windows'
import { onComposerInsert } from '../lib/composer-insert'
import { skillParts, skillQueryAt } from '../lib/skill-mentions'

type Doc = { id: string; name: string; size: number; uploaded: Uploaded | null }
import { loadCaps, noteUnsent, openLightbox, sendMessage, setPrefs, setSessionAccount, setSessionFolder, stop, switchAgent, toast, toggleAccounts, toggleProviders, useSessionAccountId, useStore } from '../store'
import type { AccountInfo, AgentEngine, Command, SessionView } from '../types'

// короткие названия режимов для поля ввода; полное описание — в подсказке и выпадающем списке
export const MODES: Record<string, { label: string; short: string; hint: string; cls: string; icon: typeof Hand }> = {
  default: { label: 'Спрашивать разрешения', short: 'Спрашивать', hint: 'перед каждым действием', cls: 'text-muted', icon: Hand },
  acceptEdits: { label: 'Принимать правки', short: 'Правки', hint: 'правки файлов без вопросов', cls: 'text-info', icon: FilePen },
  plan: { label: 'Режим плана', short: 'План', hint: 'только читает и предлагает план', cls: 'text-plan', icon: ListChecks },
  bypassPermissions: { label: 'Без подтверждений', short: 'Без вопросов', hint: 'всё без подтверждений', cls: 'text-bad', icon: Zap },
}

function ModeSelect({ value, modes, codex = false, chip = false, onChange }: { value: string; modes: string[]; codex?: boolean; chip?: boolean; onChange: (v: string) => void }) {
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const labels = codex ? CODEX_MODES : MODES
  const m = labels[value]
  const Icon = m?.icon || Hand
  return (
    <>
      <button
        ref={btn}
        onClick={() => setOpen(!open)}
        aria-label={m?.label || value}
        aria-expanded={open}
        title={`${m ? `${m.label}: ${m.hint}` : value} · Shift+Tab — сменить`}
        className={`flex items-center justify-center gap-1 rounded-full text-xs hover:bg-surface2 ${chip ? `${CHIP} min-w-9 shrink-0 whitespace-nowrap` : 'h-7 w-7'} ${open ? 'bg-surface2' : ''} ${m?.cls || ''}`}
      >
        <Icon size={14} className="shrink-0" />
      </button>
      {open && (
        <Dropdown anchor={btn} onClose={() => setOpen(false)} side="top" width={272} title="Разрешения">
          {modes.map((v) => {
            const mm = labels[v]
            const I = mm?.icon || Hand
            return (
              <MenuItem
                key={v}
                icon={<I size={16} className={mm?.cls || 'text-muted'} />}
                label={mm?.label || v}
                hint={mm?.hint}
                selected={v === value}
                onClick={() => {
                  setOpen(false)
                  onChange(v)
                }}
              />
            )
          })}
        </Dropdown>
      )}
    </>
  )
}


const CODEX_MODES: typeof MODES = {
  default: { ...MODES.default, label: 'Спрашивать', short: 'Спрашивать', hint: 'песочница workspace-write, команды и правки — с вашего разрешения' },
  plan: { ...MODES.plan, label: 'Только чтение', short: 'Чтение', hint: 'песочница read-only, без запросов разрешений' },
  acceptEdits: { ...MODES.acceptEdits, label: 'Доступ к проекту', short: 'Проект', hint: 'песочница workspace-write, правки файлов без вопросов' },
  bypassPermissions: { ...MODES.bypassPermissions, label: 'Полный доступ', short: 'Полный доступ', hint: 'без песочницы и запросов разрешений' },
}

const coarse = typeof window !== 'undefined' && window.matchMedia('(pointer: coarse)').matches
const INPUT_STYLE = 'w-full px-5 pt-3 pb-0.5 md:px-[calc(var(--composer-pad)+8px)] md:pt-[calc(var(--composer-pad)+4px)] [font-size:15px] [@media(pointer:coarse)]:[font-size:16px] leading-relaxed'

// Картинки могут быть больше квоты sessionStorage. Держим их в памяти при смене чата.
const draftImages = new Map<string, Attachment[]>()

function readDraftSkills(sid: string): string[] {
  try {
    const names: unknown = JSON.parse(sessionStorage.getItem(`draft-skills:${sid}`) || '[]')
    return Array.isArray(names) ? names.filter((name) => typeof name === 'string') : []
  } catch { return [] }
}

export function Composer({ view }: { view: SessionView }) {
  const meta = useStore((s) => s.meta)
  const conn = useStore((s) => s.conn)
  const pc = usePcName()
  const mobile = useIsMobile()
  const [text, setText] = useState(() => sessionStorage.getItem(`draft:${view.sid}`) || '')
  const ref = useRef<HTMLTextAreaElement>(null)
  const [expanded, setExpanded] = useState(false)
  // Гасильщик click после pointerdown по стрелке: layout успевает сдвинуться, и click
  // пришёл бы уже в другую кнопку под пальцем.
  const swallowClick = useRef<(() => void) | null>(null)
  const suppressNextClick = () => {
    swallowClick.current?.()
    // Если touchstart отменил синтетический click, не гасим следующее касание
    // или активацию кнопки с клавиатуры.
    const swallow = (event: MouseEvent) => {
      if (event.detail === 0) return
      event.preventDefault()
      event.stopPropagation()
      cleanup()
    }
    const cleanup = () => {
      document.removeEventListener('pointerdown', cleanup, true)
      document.removeEventListener('click', swallow, true)
      window.clearTimeout(timer)
      if (swallowClick.current === cleanup) swallowClick.current = null
    }
    const timer = window.setTimeout(cleanup, 500)
    document.addEventListener('pointerdown', cleanup, true)
    document.addEventListener('click', swallow, true)
    swallowClick.current = cleanup
  }
  useEffect(() => () => swallowClick.current?.(), [])
  // Кнопка раскрытия на iOS не должна забирать фокус у поля: иначе вместе с панелью
  // сворачивается клавиатура. Нативный не-пассивный touchstart гасит фокус до его смены;
  // React-слушатель touchstart пассивный и preventDefault там не работает.
  const expandBtn = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const el = expandBtn.current
    if (!mobile || !el) return
    const stop = (e: TouchEvent) => e.preventDefault()
    el.addEventListener('touchstart', stop, { passive: false })
    return () => el.removeEventListener('touchstart', stop)
  }, [mobile])
  const actionBtn = useRef<HTMLButtonElement>(null)
  const [keyboardOpen, setKeyboardOpen] = useState(false)
  useEffect(() => {
    const input = ref.current
    if (!mobile || !input) { setKeyboardOpen(false); return }
    const viewport = window.visualViewport
    const chat = input.closest<HTMLElement>('[data-page-scroll]')
    const height = () => viewport?.height ?? window.innerHeight
    let restingHeight = height()
    const update = () => {
      if (viewport && viewport.scale !== 1) return
      const focused = document.activeElement === input
      if (!focused) restingHeight = height()
      // Chromium can resize both viewports. On iOS only the visual viewport may shrink.
      const open = focused && Math.max(restingHeight, window.innerHeight) - height() > 120
      setKeyboardOpen(open)
      // Safari при фокусе ещё и сдвигает видимую область. Отсчёт от её нижней
      // границы не даёт второй раз компенсировать уже выполненный сдвиг.
      if (chat && viewport) {
        if (open) {
          chat.style.setProperty('--chat-view-top', `${viewport.offsetTop}px`)
          chat.style.setProperty('--chat-view-bottom', `${viewport.offsetTop + viewport.height}px`)
        } else {
          chat.style.removeProperty('--chat-view-top')
          chat.style.removeProperty('--chat-view-bottom')
        }
      }
    }
    input.addEventListener('focus', update)
    input.addEventListener('blur', update)
    window.addEventListener('resize', update)
    viewport?.addEventListener('resize', update)
    if (chat) viewport?.addEventListener('scroll', update)
    update()
    return () => {
      input.removeEventListener('focus', update)
      input.removeEventListener('blur', update)
      window.removeEventListener('resize', update)
      viewport?.removeEventListener('resize', update)
      viewport?.removeEventListener('scroll', update)
      chat?.style.removeProperty('--chat-view-top')
      chat?.style.removeProperty('--chat-view-bottom')
    }
  }, [mobile])
  const mirror = useRef<HTMLDivElement>(null)
  const [caret, setCaret] = useState<number | null>(null)
  const [dismissed, setDismissed] = useState<{ text: string; caret: number | null } | null>(null)
  const [skillNames, setSkillNames] = useState(() => readDraftSkills(view.sid))
  const fileRef = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<Attachment[]>(() => draftImages.get(view.sid) || [])
  const [docs, setDocs] = useState<Doc[]>(() => sessionFiles(view.sid).map((u) => ({ id: crypto.randomUUID(), name: u.name, size: u.size, uploaded: u })))
  const [drag, setDrag] = useState(false)
  const [attachMenu, setAttachMenu] = useState(false)
  const attachBtn = useRef<HTMLButtonElement>(null)
  const [browser, setBrowser] = useState(false)
  const [folderMenu, setFolderMenu] = useState(false)
  const [changingFolder, setChangingFolder] = useState(false)
  const folderBtn = useRef<HTMLButtonElement>(null)
  const folder = sessionFolder(view)
  const projects = useStore((s) => s.projects)
  const project = view.projectId ? projects.find((item) => item.id === view.projectId) : undefined
  const folderTitle = project ? `${project.name} · ${folder || ''}` : folder || 'Выбрать папку или проект'
  const supportsDelegation = useStore((s) => s.meta?.supports_delegation)
  const teamCwd = supportsDelegation && folder ? folder : null
  const teamSize = useTeamSize(teamCwd)
  const [switching, setSwitching] = useState(false)
  const [agentMenu, setAgentMenu] = useState(false)
  const agentBtn = useRef<HTMLButtonElement>(null)
  const accounts = useStore((s) => s.accounts)
  const accountIds: Record<AgentEngine, string | null> = {
    claude: useSessionAccountId(view.sid, 'claude'), codex: useSessionAccountId(view.sid, 'codex'), api: useSessionAccountId(view.sid, 'api'),
  }
  const currentEngine: AgentEngine = view.engine || 'claude'
  const isApi = currentEngine === 'api'
  // Аккаунты без завершённого входа не выбираются; текущий аккаунт чата виден всегда.
  // API-провайдеры — отдельный агент: каждый провайдер своей строкой, без подписи «Claude».
  const readyAccounts = (engine: AgentEngine) => accounts.filter((a) => a.engine === engine && (engine === 'api' || a.status === 'ok' || a.id === accountIds[engine]))
  const agentChoices = AGENT_ENGINES.flatMap((engine) => {
    const list = readyAccounts(engine)
    if (list.length) return list.map((account) => ({ engine, account: account as AccountInfo | null }))
    return engine === 'api' ? [] : [{ engine, account: null as AccountInfo | null }]
  })
  const choiceLabel = (engine: AgentEngine, account: AccountInfo | null | undefined) => engine === 'api'
    ? account?.name || 'API-провайдер'
    : account && readyAccounts(engine).length > 1 ? `${ENGINE_NAME[engine]} · ${account.name}` : ENGINE_NAME[engine]
  const choiceHint = (engine: AgentEngine, account: AccountInfo | null) => engine === 'api'
    ? [account?.base_url?.replace(/^https?:\/\//, ''), account?.status === 'ok' ? null : 'ключ не проверен'].filter(Boolean).join(' · ') || undefined
    : account?.email || undefined
  const currentAccount = accounts.find((a) => a.id === accountIds[currentEngine])
  const agentLabel = choiceLabel(currentEngine, currentAccount)
  const agentName = isApi ? currentAccount?.name || 'модели' : ENGINE_NAME[currentEngine]
  const chooseAgent = async (engine: AgentEngine, account: AccountInfo | null) => {
    setAgentMenu(false)
    const sameAccount = !account || account.id === accountIds[engine]
    if (engine === currentEngine && sameAccount) return
    setSwitching(true)
    try {
      if (engine !== currentEngine) await switchAgent(view.sid, engine)
      if (!sameAccount) await setSessionAccount(view.sid, engine, account.id)
    } catch (error: any) {
      toast(error.message)
    } finally {
      setSwitching(false)
    }
  }
  const [commands, setCommands] = useState<Command[] | null>(null)
  const [cmdIndex, setCmdIndex] = useState(0)
  const running = view.state.running

  // Codex использует $, API-провайдеры — /. У Claude остаётся нативное меню команд.
  const codex = currentEngine === 'codex'
  const prefix = codex ? '$' : '/'
  const localSkills = codex || isApi
  const skill = useMemo(() => localSkills && caret !== null ? skillQueryAt(text, caret, prefix) : null, [localSkills, text, caret, prefix])
  const slash = localSkills ? null : /^\/(\S*)$/.exec(text)
  // «@» в начале — список агентов (субагенты Claude / роли Codex) в том же меню
  const at = isApi ? null : /^@(\S*)$/.exec(text)
  const atMenu = !skill && !slash && !!at
  const slashQuery = dismissed?.text === text && dismissed.caret === caret ? null
    : skill ? skill.query : slash ? slash[1].toLowerCase() : at ? at[1].toLowerCase().replace(/^agent-/, '') : null
  const commandQueryOpen = slashQuery !== null
  const [agentCmds, setAgentCmds] = useState<Command[]>([])
  useEffect(() => {
    let cancelled = false
    if (commandQueryOpen) {
      setCommands(null)
      loadCaps(view.sid).then((c) => {
        if (cancelled) return
        setCommands(c.commands)
        setAgentCmds((c.agents || []).map((a) => ({ name: a.name, description: a.description, argumentHint: '', builtin: false, aliases: [] })))
      }).catch(() => { if (!cancelled) setCommands([]) })
    }
    return () => { cancelled = true }
  }, [commandQueryOpen, view.sid, view.engine, view.cwd])
  const matches = useMemo(() => {
    if (slashQuery === null || !commands) return []
    const list = (atMenu ? agentCmds : commands).filter((c) => c.name.toLowerCase().includes(slashQuery) || c.aliases.some((a) => a.toLowerCase().startsWith(slashQuery)))
    // точное совпадение начала имени — выше; свои скиллы — выше встроенных
    return list.sort((a, b) => Number(!a.name.toLowerCase().startsWith(slashQuery)) - Number(!b.name.toLowerCase().startsWith(slashQuery)) || Number(a.builtin) - Number(b.builtin)).slice(0, 50)
  }, [slashQuery, commands, atMenu, agentCmds])
  useEffect(() => setCmdIndex(0), [slashQuery])
  const trackCaret = (el: HTMLTextAreaElement) => {
    const position = el.selectionStart === el.selectionEnd ? el.selectionStart : null
    setCaret(position)
    if (dismissed && dismissed.caret !== position) setDismissed(null)
  }
  const pickCommand = (c: Command) => {
    const el = ref.current
    if (skill && el) {
      const after = text.slice(skill.end)
      const replacement = `${prefix}${c.name}${after ? '' : ' '}`
      el.focus()
      el.setRangeText(replacement, skill.start, skill.end, 'end')
      const nextCaret = el.selectionEnd + (/^[ \t]/.test(after) ? 1 : 0)
      el.setSelectionRange(nextCaret, nextCaret)
      setDismissed({ text: el.value, caret: nextCaret })
      setCaret(nextCaret)
      setText(el.value)
      setSkillNames((names) => names.includes(c.name) ? names : [...names, c.name])
      return
    }
    setText(atMenu ? agentMention(codex ? 'codex' : 'claude', c.name) : `${prefix}${c.name} `)
    el?.focus()
  }
  const draftParts = useMemo(() => skillParts(text, localSkills ? skillNames : [], prefix), [text, localSkills, skillNames, prefix])
  const hasSkill = draftParts.some((part) => part.skill)
  const uploading = docs.some((d) => !d.uploaded)
  const hasContent = !!text.trim() || files.length > 0 || docs.length > 0
  // То же для кнопки отправки/остановки: касание не должно забирать фокус у поля,
  // иначе iOS сворачивает клавиатуру и сдвигает поле до click.
  useEffect(() => {
    const el = actionBtn.current
    if (!mobile || !el) return
    const stop = (e: TouchEvent) => e.preventDefault()
    el.addEventListener('touchstart', stop, { passive: false })
    return () => el.removeEventListener('touchstart', stop)
  }, [mobile, running, hasContent])
  // Скрепка: при открытой клавиатуре её тап тоже не должен забирать фокус у поля.
  // Слушатель нативный и не-пассивный — React-обработчик touchstart пассивный.
  useEffect(() => {
    const el = attachBtn.current
    if (!mobile || !el) return
    const stop = (e: TouchEvent) => e.preventDefault()
    el.addEventListener('touchstart', stop, { passive: false })
    return () => el.removeEventListener('touchstart', stop)
  }, [mobile])

  // картинки — Claude видит их напрямую; остальные файлы загружаются на ПК, Claude получает путь
  const addFiles = async (list: FileList | File[]) => {
    for (const f of [...list]) {
      const isImage = f.type.startsWith('image/') && f.type !== 'image/svg+xml'
      if (isImage) {
        try {
          const a = await prepareImage(f)
          setFiles((prev) => (prev.length >= 10 ? prev : [...prev, a]))
        } catch (e: any) {
          toast(e.message)
        }
        continue
      }
      const id = crypto.randomUUID()
      setDocs((prev) => [...prev, { id, name: f.name, size: f.size, uploaded: null }])
      uploadFile(f)
        .then((u) => setDocs((prev) => prev.map((d) => (d.id === id ? { ...d, uploaded: u } : d))))
        .catch((e) => {
          toast(e.message)
          setDocs((prev) => prev.filter((d) => d.id !== id))
        })
    }
  }

  useEffect(() => onComposerInsert(view.sid, (t, append) => {
    setText((prev) => (append && prev.trim() ? `${prev.trimEnd()}\n\n${t}` : t))
    ref.current?.focus()
  }), [view.sid])

  // Composer монтируется заново для каждого sid.
  useEffect(() => {
    if (!coarse) ref.current?.focus()
  }, [])

  useEffect(() => {
    if (files.length) draftImages.set(view.sid, files)
    else draftImages.delete(view.sid)
  }, [view.sid, files])

  useEffect(() => {
    saveSessionFiles(view.sid, docs.flatMap((d) => d.uploaded ? [d.uploaded] : []))
  }, [view.sid, docs])

  useEffect(() => {
    if (text) sessionStorage.setItem(`draft:${view.sid}`, text)
    else sessionStorage.removeItem(`draft:${view.sid}`)
    const el = ref.current
    if (el) {
      el.style.height = 'auto'
      el.style.height = Math.min(el.scrollHeight, window.innerHeight * 0.4) + 'px'
      if (mirror.current) mirror.current.scrollTop = el.scrollTop
    }
  }, [text, hasSkill, view.sid])

  // У нового чата набранное служит названием вкладки, пока сообщение не отправлено
  const hasAttachments = files.length > 0 || docs.some((d) => d.uploaded)
  useEffect(() => noteUnsent(view.sid, text, hasAttachments), [view.sid, text, hasAttachments])

  useEffect(() => {
    if (skillNames.length) sessionStorage.setItem(`draft-skills:${view.sid}`, JSON.stringify(skillNames))
    else sessionStorage.removeItem(`draft-skills:${view.sid}`)
  }, [skillNames, view.sid])

  // Нажатие пальцем срабатывает сразу на касании: click после сворачивания клавиатуры
  // приходит уже мимо кнопки. Мышь и клавиатура по-прежнему работают через click.
  const tapAction = (e: ReactPointerEvent<HTMLButtonElement>, action: () => void) => {
    if (e.pointerType === 'mouse') return
    if (e.currentTarget.disabled) return
    e.preventDefault()
    suppressNextClick()
    action()
  }

  const submit = () => {
    const t = text.trim()
    if (changingFolder || uploading || (!t && !files.length && !docs.length)) return
    const selected = [...new Set(draftParts.flatMap((part) => part.skill ? [part.text.slice(1)] : []))]
    if (sendMessage(view.sid, t, files, docs.map((d) => d.uploaded!), selected)) {
      setText('')
      setSkillNames([])
      setFiles([])
      setDocs([])
    }
  }

  const modes = view.engine === 'codex' ? meta?.codex_modes || ['plan', 'acceptEdits', 'bypassPermissions'] : meta?.modes || Object.keys(MODES)
  const cycleMode = () => {
    const i = modes.indexOf(view.prefs.mode)
    setPrefs(view.sid, { mode: modes[(i + 1) % modes.length] })
  }


  // На телефоне тексту «в очереди» нет места — число в углу кнопки отправки.
  const queuedBadge = mobile && view.state.queued > 0 && (
    <span aria-hidden="true" className="absolute -top-0.5 right-0 min-w-4 rounded-full bg-surface2 px-1 font-mono text-[10px] leading-4 text-fg ring-1 ring-line">{view.state.queued}</span>
  )

  // Папка, режим, агент и модель: на телефоне — над полем, на ПК — в нижней строке. Рендерятся один раз.
  // При нехватке места первым сжимается агент: короткое название модели остаётся целым.
  // У чата с сообщениями папку на телефоне меняют из меню чата: строка над полем там только для нового чата.
  const folderControl = view.loaded && (view.items.length === 0 || !mobile) && (
    <>
      <button ref={folderBtn} type="button" aria-label="Папка или проект сессии" aria-haspopup="menu" aria-expanded={folderMenu}
        disabled={changingFolder || conn !== 'online' || view.state.running}
        title={view.state.running ? 'Дождитесь окончания ответа, чтобы сменить папку' : folderTitle} onClick={() => setFolderMenu(!folderMenu)}
        className={`flex min-w-0 items-center gap-1 rounded-full text-xs text-muted hover:bg-surface2 hover:text-fg disabled:opacity-50 ${mobile ? `${CHIP} max-w-full` : 'h-7 max-w-[11rem] border border-line px-2.5'}`}>
        {changingFolder ? <Loader2 size={14} className="shrink-0 animate-spin" /> : <FolderOpen size={14} className="shrink-0" />}
        <span className={`truncate ${mobile ? '' : 'cq-label'}`}>{project ? project.name : folder ? folderLabel(folder) : view.items.length ? 'Без папки' : 'Выбрать папку'}</span>
        <ChevronDown size={11} className="shrink-0 opacity-60" />
      </button>
      {folderMenu && <FolderPicker anchor={folderBtn} selected={folder} selectedProject={view.projectId ?? null} onClose={() => setFolderMenu(false)} onPick={async (path, picked, projectId) => {
        setChangingFolder(true)
        try {
          await setSessionFolder(view.sid, path, projectId ?? null)
          setDocs((prev) => [...prev, ...picked.map((u) => ({ id: crypto.randomUUID(), name: u.name, size: u.size, uploaded: u }))].slice(0, 20))
        } finally {
          setChangingFolder(false)
        }
      }} />}
    </>
  )
  const settingsControls = (
    <>
      <ModeSelect chip={mobile} codex={view.engine === 'codex'} value={view.engine === 'codex' && view.prefs.mode === 'default' ? 'acceptEdits' : view.prefs.mode} modes={modes} onChange={(mode) => setPrefs(view.sid, { mode })} />
      <button
        ref={agentBtn}
        type="button"
        aria-label="Агент для следующего сообщения"
        aria-haspopup="menu"
        aria-expanded={agentMenu}
        title={`${agentLabel}${currentAccount ? ` (${accountLabel(currentAccount)})` : ''}. Агент и аккаунт для следующего сообщения, история передаётся автоматически.`}
        className={`flex items-center gap-1 rounded-full text-xs hover:bg-surface2 hover:text-fg disabled:opacity-50 ${mobile ? `${CHIP} min-w-[72px] flex-[0_10000_auto] justify-center` : 'min-w-0 px-2.5 py-1'} ${agentMenu ? 'bg-surface2 text-fg' : 'text-muted'}`}
        disabled={switching || changingFolder || conn !== 'online'}
        onClick={() => setAgentMenu(!agentMenu)}
      >
        <span className={`truncate ${mobile ? 'min-w-0' : 'max-w-[9rem]'}`}>{agentLabel}</span>
        {switching ? <Loader2 size={12} className="shrink-0 animate-spin" /> : !mobile && <ChevronDown size={12} className="shrink-0 opacity-60" />}
      </button>
      {agentMenu && (
        <Dropdown anchor={agentBtn} onClose={() => setAgentMenu(false)} side="top" width={280} title="Агент и аккаунт">
          {agentChoices.map(({ engine, account }) => (
            <MenuItem
              key={account?.id || engine}
              label={choiceLabel(engine, account)}
              hint={choiceHint(engine, account)}
              selected={engine === currentEngine && (!account || account.id === accountIds[engine])}
              onClick={() => { void chooseAgent(engine, account) }}
            />
          ))}
          <MenuDivider />
          <MenuItem label="Управлять аккаунтами" onClick={() => { setAgentMenu(false); toggleAccounts(true) }} />
          <MenuItem label="API-провайдеры" hint={agentChoices.some((c) => c.engine === 'api') ? undefined : 'tooken.club, OpenRouter и другие'} onClick={() => { setAgentMenu(false); toggleProviders(true) }} />
        </Dropdown>
      )}
      <ModelPicker key={view.engine} view={view} chip={mobile} />
    </>
  )
  // Скрепка: на телефоне — в верхней строке слева от переключателя режима, на ПК — у поля ввода.
  const attachButton = (
    <button
      ref={attachBtn}
      title="Прикрепить файл · Ctrl+V — вставить картинку"
      aria-label="Прикрепить файл"
      onPointerDown={(e) => tapAction(e, () => setAttachMenu((v) => !v))}
      onClick={() => setAttachMenu(!attachMenu)}
      className={mobile
        ? `flex min-w-9 shrink-0 items-center justify-center rounded-full hover:bg-surface2 hover:text-fg ${CHIP} ${attachMenu ? 'bg-surface2 text-fg' : 'text-muted'}`
        : `flex h-7 w-7 items-center justify-center rounded-full hover:bg-surface2 hover:text-fg ${attachMenu ? 'bg-surface2 text-fg' : 'text-muted'}`}
    >
      <Paperclip size={16} />
    </button>
  )
  const attachControl = (
    <>
      {mobile ? attachButton : <div className="relative">{attachButton}</div>}
      {attachMenu && (
        <Dropdown anchor={attachBtn} onClose={() => setAttachMenu(false)} side="top" width={240} title="Прикрепить">
          <MenuItem
            icon={<Smartphone size={16} className="text-muted" />}
            label="С этого устройства"
            hint="загрузить файл или фото"
            onClick={() => {
              setAttachMenu(false)
              fileRef.current?.click()
            }}
          />
          <MenuItem
            icon={<Monitor size={16} className="text-accent" />}
            label={pc}
            hint="выбрать в проводнике"
            onClick={() => {
              setAttachMenu(false)
              setBrowser(true)
            }}
          />
        </Dropdown>
      )}
    </>
  )

  return (
    <div className={`composer-dock shrink-0 md:safe-bottom md:px-6 md:pt-2 ${keyboardOpen ? 'keyboard-open' : ''}`}>
      <div className="relative mx-auto layout-content">
        {slashQuery !== null && (
          <div className="absolute inset-x-0 bottom-full z-20 mb-2 max-h-[45vh] overflow-y-auto rounded-xl border border-line bg-surface py-1 shadow-2xl">
            {commands === null ? (
              <div className="flex items-center gap-2 px-3 py-3 text-sm text-faint"><Loader2 size={14} className="animate-spin" /> {atMenu ? 'Загружаю агентов…' : 'Загружаю скиллы…'}</div>
            ) : matches.length === 0 ? (
              <div className="px-3 py-3 text-sm text-faint">{atMenu ? 'Нет такого агента — можно отправить как текст' : 'Нет такой команды — можно отправить как текст'}</div>
            ) : (
              matches.map((c, i) => (
                <button
                  key={c.name}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => pickCommand(c)}
                  onMouseEnter={() => setCmdIndex(i)}
                  className={`block w-full px-3 py-2 text-left ${i === cmdIndex ? 'bg-surface2' : ''}`}
                >
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="font-mono text-[13px]">{atMenu ? (view.engine === 'codex' ? 'роль ' : '@agent-') : prefix}{c.name}</span>
                    {c.argumentHint && <span className="font-mono text-[11px] text-faint">{c.argumentHint}</span>}
                    {c.builtin && <span className="text-[10px] text-faint">встроенная</span>}
                  </div>
                  {c.description && <div className="line-clamp-1 text-xs text-muted">{c.description.replace(/^\([^)]*\)\s*/, '')}</div>}
                </button>
              ))
            )}
          </div>
        )}
        <div
          data-expanded={mobile && expanded || undefined}
          className={`composer rounded-t-2xl border-t bg-surface shadow-[0_-4px_20px_rgba(0,0,0,0.08)] md:rounded-[var(--composer-r)] md:border md:pb-0 md:shadow-[0_10px_40px_-12px_rgba(0,0,0,0.35)] md:focus-within:border-faint/70 ${drag ? 'border-accent' : 'border-line'}`}
          onDragOver={(e) => {
            if (e.dataTransfer.types.includes('Files')) {
              e.preventDefault()
              setDrag(true)
            }
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDrag(false)
            addFiles(e.dataTransfer.files)
          }}
        >
          {mobile && (
            // z-[2]: иначе поле ввода перекрывает нижние 4px области касания чипов
            <div className="composer-settings relative z-[2] flex flex-col gap-2.5 px-2 pt-2">
              {folderControl && <div className="flex min-w-0">{folderControl}</div>}
              <div className="flex min-w-0 items-center gap-1.5">{attachControl}{settingsControls}</div>
            </div>
          )}
          {(files.length > 0 || docs.length > 0) && (
            <div className="composer-attachments flex gap-2 overflow-x-auto px-3 pt-3 md:px-[var(--composer-pad)] md:pt-[var(--composer-pad)]">
              {docs.map((d) => (
                <div key={d.id} className="relative flex h-16 w-44 shrink-0 items-center gap-2 rounded-lg border border-line bg-bg px-2.5">
                  {d.uploaded ? <FileText size={20} className="shrink-0 text-accent" /> : <Loader2 size={20} className="shrink-0 animate-spin text-faint" />}
                  <div className="min-w-0">
                    <div className="truncate text-xs">{d.name}</div>
                    <div className="text-[11px] text-faint">{d.uploaded ? fileSize(d.size) : 'загрузка…'}</div>
                  </div>
                  <button
                    title="Убрать"
                    onClick={() => setDocs((prev) => prev.filter((x) => x.id !== d.id))}
                    className="absolute -top-1.5 -right-1.5 flex h-5 w-5 items-center justify-center rounded-full border border-line bg-surface2 text-muted hover:text-fg"
                  >
                    <X size={11} />
                  </button>
                </div>
              ))}
              {files.map((f) => (
                <div key={f.id} className="relative shrink-0">
                  <img src={f.url} alt="" onClick={() => openLightbox(f.url)} className="h-16 w-16 cursor-zoom-in rounded-lg border border-line object-cover" />
                  <button
                    title="Убрать"
                    onClick={() => setFiles((prev) => prev.filter((x) => x.id !== f.id))}
                    className="absolute -top-1.5 -right-1.5 flex h-5 w-5 items-center justify-center rounded-full border border-line bg-surface2 text-muted hover:text-fg"
                  >
                    <X size={11} />
                  </button>
                </div>
              ))}
            </div>
          )}
          {mobile && <button ref={expandBtn} className="composer-expand" type="button" aria-label="Действия и настройки сообщения"
            aria-expanded={expanded} title={expanded ? 'Скрыть действия и настройки' : 'Показать действия и настройки'}
            onPointerDown={(e) => {
              if (e.pointerType === 'mouse' && e.button !== 0) return
              // При открытой клавиатуре первый тап сначала сворачивает её и сдвигает поле —
              // click приходит уже мимо кнопки. Раскрываем панель сразу на касании.
              suppressNextClick()
              const input = ref.current
              // Фокус возвращаем только если поле уже было в фокусе (клавиатура открыта):
              // иначе тап по стрелке сам поднял бы клавиатуру.
              const hadFocus = !!input && document.activeElement === input
              // Кнопка не должна забирать фокус у поля — клавиатура остаётся открытой.
              e.preventDefault()
              if (hadFocus && document.activeElement !== input) input.focus({ preventScroll: true })
              setExpanded((v) => !v)
            }}
            onClick={() => setExpanded((v) => !v)}><ChevronUp size={20} /></button>}
          <div className="composer-input relative">
            {hasSkill && <div ref={mirror} aria-hidden="true"
              className={`${INPUT_STYLE} pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words text-transparent [scrollbar-gutter:stable]`}>
              {draftParts.map((part, i) => part.skill ? <span key={i} className="rounded bg-accent/20 ring-1 ring-accent/25">{part.text}</span> : part.text)}{'\u200b'}
            </div>}
            <textarea
              onPaste={(e) => {
                const clipboard = e.clipboardData
                const pastedFiles = clipboard.files.length ? clipboard.files : Array.from(clipboard.items)
                  .filter((item) => item.kind === 'file')
                  .map((item) => item.getAsFile())
                  .filter((file) => file !== null)
                if (!pastedFiles.length) return
                e.preventDefault()
                void addFiles(pastedFiles)
              }}
              ref={ref}
              rows={1}
              value={text}
              onChange={(e) => {
                setText(e.currentTarget.value)
                setDismissed(null)
                trackCaret(e.currentTarget)
              }}
              onFocus={(e) => trackCaret(e.currentTarget)}
              onSelect={(e) => trackCaret(e.currentTarget)}
              onBlur={() => setCaret(null)}
              onScroll={(e) => { if (mirror.current) mirror.current.scrollTop = e.currentTarget.scrollTop }}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing) return
                if (e.key === 'Escape' && commandQueryOpen) {
                  e.preventDefault()
                  e.stopPropagation()
                  setDismissed({ text, caret })
                  return
                }
                if (matches.length > 0) {
                  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                    e.preventDefault()
                    setCmdIndex((i) => (i + (e.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length)
                    return
                  }
                  if (!e.shiftKey && (e.key === 'Tab' || e.key === 'Enter')) {
                    e.preventDefault()
                    pickCommand(matches[cmdIndex] || matches[0])
                    return
                  }
                }
                if (e.key === 'Enter' && !e.shiftKey && !coarse) {
                  e.preventDefault()
                  submit()
                } else if (e.key === 'Tab' && e.shiftKey) {
                  e.preventDefault()
                  cycleMode()
                } else if (e.key === 'Escape' && running) {
                  stop(view.sid)
                }
              }}
              placeholder={running ? `${agentName} отвечает — сообщение встанет в очередь…` : `Напишите задачу для ${agentName}…`}
              className={`${INPUT_STYLE} relative block max-h-[40vh] resize-none bg-transparent outline-none placeholder:text-faint ${hasSkill ? '[scrollbar-gutter:stable]' : ''}`}
            />
          </div>
          <div className="composer-controls flex items-center gap-1 px-2 md:flex-wrap md:px-[var(--composer-pad)] md:pb-[var(--composer-pad)]">
            {/* на телефоне кнопки сжимаются до 36px и помещаются без прокрутки */}
            <div className="composer-extra flex min-w-0 flex-1 items-center md:flex-wrap md:gap-0.5 md:[&>*]:shrink-0">
            {!mobile && folderControl}
            <input
              ref={fileRef}
              type="file"
              multiple
              hidden
              onChange={(e) => {
                if (e.target.files) addFiles(e.target.files)
                e.target.value = ''
              }}
            />
            {!mobile && attachControl}
            {!isApi && <button
              title="Скиллы, агенты, MCP, контекст"
              onClick={() => openWindow('caps')}
              className="flex h-11 w-11 items-center justify-center rounded-full max-md:min-w-9 max-md:flex-[0_1_44px] md:h-7 md:w-7 text-muted hover:bg-surface2 hover:text-fg"
            >
              <Sparkles size={16} />
            </button>}
            <ComposerAddons onInsert={(snippet) => {
              setText((draft) => draft ? `${draft}\n\n${snippet}` : snippet)
              ref.current?.focus()
            }} />
            {teamCwd && !isApi && <button
              type="button"
              title="Исполнители проекта: кому ведущий агент может поручить часть работы"
              aria-label="Исполнители проекта"
              onClick={() => openWindow('team')}
              className={`flex h-11 min-w-9 items-center justify-center gap-1 rounded-full text-xs max-md:relative max-md:flex-[0_1_44px] md:h-7 md:min-w-7 md:shrink-0 md:px-1.5 hover:bg-surface2 hover:text-fg ${teamSize ? 'text-fg' : 'text-muted'}`}
            >
              <UsersRound size={15} />
              {!!teamSize && <span className="rounded-full bg-surface2 px-1.5 font-mono text-[10px] text-fg max-md:absolute max-md:top-1 max-md:right-0 max-md:px-1 max-md:leading-[14px]">{teamSize}</span>}
            </button>}
            {browser && (
              <FileBrowser
                mode="files"
                initialPath={view.cwd || undefined}
                title={`Файлы · ${pc}`}
                onClose={() => setBrowser(false)}
                onPickFiles={(picked) => {
                  setBrowser(false)
                  setDocs((prev) => [...prev, ...picked.map((u) => ({ id: crypto.randomUUID(), name: u.name, size: u.size, uploaded: u }))].slice(0, 20))
                }}
              />
            )}
            {!mobile && <span aria-hidden="true" className="mx-1 h-4 w-px bg-line" />}
            {!mobile && settingsControls}
            </div>
            <div className="composer-send ml-auto flex shrink-0 items-center gap-0.5 pl-1 md:gap-2">
              {!mobile && view.state.queued > 0 && <span className="text-xs text-faint">в очереди: {view.state.queued}</span>}
              {view.engine !== 'api' && <LimitsBadge engine={view.engine || 'claude'} sid={view.sid} />}
              {running && !hasContent ? (
                <button
                  ref={actionBtn}
                  title="Остановить (Esc)"
                  aria-label={queuedBadge ? `Остановить, в очереди: ${view.state.queued}` : 'Остановить'}
                  onPointerDown={(e) => tapAction(e, () => stop(view.sid))}
                  onClick={() => stop(view.sid)}
                  className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full md:h-8 md:w-8 bg-surface2 text-fg hover:bg-line"
                >
                  <Square size={13} fill="currentColor" />
                  {queuedBadge}
                </button>
              ) : (
                <button
                  ref={actionBtn}
                  aria-label={`${running ? 'Поставить в очередь' : 'Отправить'}${queuedBadge ? `, в очереди: ${view.state.queued}` : ''}`}
                  title={running ? 'Поставить в очередь (Enter)' : 'Отправить (Enter) · Shift+Enter — новая строка'}
                  disabled={switching || changingFolder || uploading || !hasContent || conn !== 'online'}
                  onPointerDown={(e) => tapAction(e, submit)}
                  onClick={submit}
                  className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full md:h-8 md:w-8 bg-accent text-on-accent transition-colors hover:bg-accent-hi disabled:bg-surface2 disabled:text-faint"
                >
                  <ArrowUp size={17} strokeWidth={2.5} />
                  {queuedBadge}
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
