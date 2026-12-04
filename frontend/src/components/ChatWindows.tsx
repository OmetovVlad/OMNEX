import { Sparkles, UsersRound } from '../lib/icons'
import { insertIntoComposer } from '../lib/composer-insert'
import { sessionFolder } from '../lib/sessions'
import { closeWindow, useWindows } from '../lib/windows'
import { useStore } from '../store'
import { CapsPanel } from './CapsPanel'
import { DelegationDialog } from './DelegationTeam'
import { Window } from './Window'

/**
 * Окна, относящиеся к проекту и агенту текущего чата: «Возможности» и «Исполнители».
 * Они не привязаны к чату намертво — при переключении показывают проект открытого сейчас чата,
 * а «Вставить» отправляет текст в его поле ввода.
 */
export function ChatWindows() {
  const capsOpen = useWindows((s) => !!s.open.caps)
  const teamOpen = useWindows((s) => !!s.open.team)
  const view = useStore((s) => (s.current ? s.views[s.current] : undefined))
  const supportsDelegation = useStore((s) => s.meta?.supports_delegation)
  const folder = view ? sessionFolder(view) : null
  const insert = (text: string) => { if (view) insertIntoComposer(view.sid, text) }

  return <>
    {capsOpen && (view && view.engine !== 'api'
      ? <CapsPanel key={`${folder || ''}|${view.engine}`} sid={view.sid} onClose={() => closeWindow('caps')} onInsert={insert} />
      : <Placeholder id="caps" title="Возможности" icon={<Sparkles size={16} />}
          text={view ? 'У API-провайдера нет скиллов, субагентов и MCP — они есть у Claude и Codex.' : 'Откройте чат — здесь появятся скиллы, агенты и MCP его проекта.'} />)}
    {teamOpen && (view && folder && supportsDelegation
      ? <DelegationDialog cwd={folder} onClose={() => closeWindow('team')} onInsert={insert} />
      : <Placeholder id="team" title="Исполнители проекта" icon={<UsersRound size={16} />}
          text={!view ? 'Откройте чат проекта — здесь появятся его исполнители.' : !supportsDelegation ? 'Поручения исполнителям не поддерживаются этим сервером.' : 'У этого чата нет папки проекта. Выберите папку в поле ввода.'} />)}
  </>
}

function Placeholder({ id, title, icon, text }: { id: string; title: string; icon: React.ReactNode; text: string }) {
  return (
    <Window id={id} title={title} icon={icon} size={{ w: 520, h: 320 }} min={{ w: 360, h: 220 }} onClose={() => closeWindow(id)}>
      <div className="flex flex-1 items-center justify-center px-8 py-10 text-center text-sm text-muted">{text}</div>
    </Window>
  )
}
