import { useEffect, useState } from 'react'
import { Plus, Workflow } from '../../lib/icons'
import { loadScenarios, useScenarios } from '../../scenarios/store'
import { PageHeader, RunView } from './RunView'
import { ScenarioEditor } from './ScenarioEditor'
import { ScenarioList, TemplateDialog } from './ScenarioList'
import { primary } from '../../scenarios/labels'

/** Раздел «Сценарии»: список сценариев и прогонов, экран прогона, редактор. */
export default function Scenarios() {
  const route = useScenarios((s) => s.route)
  const [templates, setTemplates] = useState(false)
  useEffect(() => { loadScenarios() }, [])
  if (route.view === 'run') return <RunView key={route.id} id={route.id} />
  if (route.view === 'edit') return <ScenarioEditor key={route.id} id={route.id} />
  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <PageHeader title="Сценарии" subtitle="Конвейеры агентов: от задачи до выкладки, с вашим «ОК» в нужный момент"
        icon={<Workflow size={16} className="shrink-0 text-accent" />}
        actions={<button className={primary} onClick={() => setTemplates(true)}><Plus size={15} /> Новый</button>} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        <ScenarioList />
      </div>
      {templates && <TemplateDialog onClose={() => setTemplates(false)} />}
    </div>
  )
}
