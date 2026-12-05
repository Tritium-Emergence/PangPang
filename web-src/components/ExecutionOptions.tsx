import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {api} from '../api';
import type {Bot, Installation} from '../types';

export type ExecutionConfig = {
  template_id: string;
  owner_installation_id: string | null;
  collaborators: {role: string; bot_id: string; installation_id: string | null}[];
  knowledge_connection_ids: string[];
  lean_enabled: boolean;
  budget: {time_limit_s: number | null; token_limit: number | null; max_parallel_tasks: number | null; max_branches: number | null};
};
export const executionDefaults = (): ExecutionConfig => ({template_id: 'T1', owner_installation_id: null,
  collaborators: [], knowledge_connection_ids: [], lean_enabled: false,
  budget: {time_limit_s: null, token_limit: null, max_parallel_tasks: null, max_branches: null}});

const templates = [
  ['T1', '单负责人', 'Solo', '负责人直接完成并交付。', 'One owner completes and delivers.'],
  ['T2', '负责人＋审核', 'Owner + review', '先形成候选结果，独立审核后由负责人收口。', 'Prepare a candidate, review independently, then integrate.'],
  ['T3', '团队协作', 'Adaptive team', '按需要分工，负责人汇合实际结果。', 'Delegate useful scopes and integrate actual results.'],
  ['T4', '多路探索', 'Multiple routes', '有限度地比较不同路线，再收敛。', 'Compare a bounded set of routes, then converge.'],
  ['T5', '专项核查', 'Focused verification', '针对固定版本查证问题，保留独立核查记录。', 'Check a fixed candidate and preserve separate findings.'],
];
export function useExecutionWords() {
  const {i18n} = useTranslation();
  return (zh: string, en: string) => i18n.resolvedLanguage?.startsWith('en') ? en : zh;
}
export function ExecutionOptions({value, onChange, bots, installations}: {
  value: ExecutionConfig; onChange: (value: ExecutionConfig) => void; bots: Bot[]; installations: Installation[];
}) {
  const word = useExecutionWords();
  const [connections, setConnections] = useState<{id: string; title: string; enabled: boolean; installation_ids: string[]}[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api<typeof connections>('knowledge-connections').then((items) => { if (active) setConnections(items); })
      .catch((e) => { if (active) setError(String(e.message || e)); });
    return () => { active = false; };
  }, []);
  const field = 'mt-1 w-full rounded-lg border border-line bg-raised px-2 py-1.5';
  const choices = <><option value="">{word('按可用能力选择', 'Choose an available executor')}</option>{installations.filter((i) => i.enabled !== false).map((i) =>
    <option key={i.id} value={i.id}>{String(i.name || i.id)}</option>)}</>;
  const update = (patch: Partial<ExecutionConfig>) => onChange({...value, ...patch});
  return <section className="mt-4 border-t border-line pt-3" data-execution-options>
    <label className="block text-sm">{word('协作方式', 'Collaboration')}
      <select className={field} value={value.template_id} onChange={(e) => update({template_id: e.target.value})}>
        {templates.map(([id, zh, en]) => <option key={id} value={id}>{word(zh, en)}</option>)}
      </select>
    </label>
    <p className="mt-1 text-xs text-muted">{word(templates.find((t) => t[0] === value.template_id)![3], templates.find((t) => t[0] === value.template_id)![4])}</p>
    <label className="mt-3 block text-sm">{word('负责执行器', 'Owner executor')}
      <select className={field} value={value.owner_installation_id || ''} onChange={(e) => update({owner_installation_id: e.target.value || null})}>{choices}</select>
    </label>
    <details className="mt-3">
      <summary className="cursor-pointer text-sm text-brand">{word('协作者、知识与预算', 'Collaborators, knowledge and budget')}</summary>
      <fieldset className="mt-3 space-y-2">
        <legend className="text-sm">{word('协作者', 'Collaborators')}</legend>
        {value.collaborators.map((c, index) => {
          const change = (patch: Partial<typeof c>) => update({collaborators: value.collaborators.map((item, i) => i === index ? {...item, ...patch} : item)});
          return <div key={index} className="rounded-lg border border-line p-2">
            <div className="flex items-center justify-between text-xs"><span>{word('协作者', 'Collaborator')} {index + 1}</span><button type="button" onClick={() => update({collaborators: value.collaborators.filter((_, i) => i !== index)})}>{word('移除', 'Remove')}</button></div>
            <label className="block text-xs">{word('伙伴', 'Bot')}<select required className={field} value={c.bot_id} onChange={(e) => change({bot_id: e.target.value})}>{bots.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></label>
            <label className="mt-2 block text-xs">{word('角色', 'Role')}<select className={field} value={c.role} onChange={(e) => change({role: e.target.value})}>
              {[['review', '独立审核', 'Review'], ['expert', '专业执行', 'Expert'], ['research', '探索', 'Research'], ['verify', '核查', 'Verify']].map(([id, zh, en]) => <option key={id} value={id}>{word(zh, en)}</option>)}
            </select></label>
            <label className="mt-2 block text-xs">{word('执行器', 'Executor')}<select className={field} value={c.installation_id || ''} onChange={(e) => change({installation_id: e.target.value || null})}>{choices}</select></label>
          </div>;
        })}
        <button type="button" className="text-xs text-brand disabled:opacity-50" disabled={!bots.length || value.collaborators.length >= 16} onClick={() => update({collaborators: [...value.collaborators, {role: 'review', bot_id: bots[0].id, installation_id: null}]})}>＋ {word('添加协作者', 'Add collaborator')}</button>
      </fieldset>
      <fieldset className="mt-4">
        <legend className="text-sm">{word('外部知识连接', 'External knowledge')}</legend>
        {connections.filter((c) => c.enabled).map((c) => <label key={c.id} className="mt-2 flex items-start gap-2 text-sm">
          <input type="checkbox" checked={value.knowledge_connection_ids.includes(c.id)} onChange={(e) => update({knowledge_connection_ids: e.target.checked ? [...value.knowledge_connection_ids, c.id] : value.knowledge_connection_ids.filter((id) => id !== c.id)})} />
          <span>{c.title}<small className="block text-muted">{c.installation_ids.map((id) => String(installations.find((i) => i.id === id)?.name || id)).join(' · ')}</small></span>
        </label>)}
        {!connections.some((c) => c.enabled) ? <p className="mt-1 text-xs text-muted">{word('尚无可选连接。可通过 Knowledge MCP 接口登记外部知识服务。', 'No connections yet. Register an external service through the Knowledge MCP interface.')}</p> : null}
        {error ? <p role="status" className="text-xs text-warn">{error}</p> : null}
      </fieldset>
      <fieldset className="mt-4 grid grid-cols-2 gap-3">
        <legend className="mb-2 text-sm">{word('项目预算（可选）', 'Project budget (optional)')}</legend>
        {([
          ['time_limit_s', '总时限（分钟）', 'Deadline (minutes)', 44640, 60],
          ['token_limit', 'Token 软上限', 'Soft token limit', 1000000000000, 1],
          ['max_parallel_tasks', '同时执行上限', 'Concurrent tasks', 32, 1],
          ['max_branches', '项目探索／委派总上限', 'Project branch limit', 32, 1],
        ] as const).map(([key, zh, en, max, multiplier]) => <label key={key} className="text-xs">{word(zh, en)}<input type="number" min={1} max={max} step={1} className={field} placeholder={word('不限', 'No limit')} value={value.budget[key] == null ? '' : value.budget[key]! / multiplier} onChange={(e) => update({budget: {...value.budget, [key]: e.target.value === '' ? null : Number(e.target.value) * multiplier}})} /></label>)}
      </fieldset>
      <p className="mt-2 text-xs text-muted">{word('从首次工作开始计时。用量跨消息累计；未知用量和正在执行的调用可能造成超额。', 'Time starts with the first request. Usage accumulates across messages; unknown usage and in-flight calls can exceed the soft limit.')}</p>
    </details>
    <label className="mt-4 flex items-start gap-2 text-sm"><input type="checkbox" checked={value.lean_enabled} onChange={(e) => update({lean_enabled: e.target.checked})} /><span>{word('启用 Lean 形式化能力（可选）', 'Enable Lean formal verification (optional)')}<small className="mt-1 block text-muted">{word('仅在任务需要时使用；执行器会报告可用性和实际检查结果。', 'Used when relevant. The executor reports availability and actual checks.')}</small></span></label>
  </section>;
}

type ExecutionView = {configuration: ExecutionConfig; usage: {known_tokens: number; unknown_events: number; events: number; active_seconds: number; coverage: string};
  usage_sources: Record<string, {known_tokens: number; unknown_events: number}>;
  unattributed_routing_usage: {events: number; known_tokens: number; unknown_events: number};
  usage_breakdown: {source: string; installation_id?: string; purpose: string; requested_model?: string; reported_models: string[]; known_tokens: number; unknown_events: number; active_seconds: number}[];
  task_count: number; task_measurements: {task_id: string; installation_id: string; role: string; status: string; measured?: {total_tokens: number | null; coverage: string}; native_duration_seconds: number | null; timing: {wall_seconds: number | null; approval_wait_seconds: number | null; queue_seconds: number | null; open: boolean}}[];
  summaries: {id: string; summary: string; status: string; created: number; observed_errors: string[]; semantic_status: string; assessment?: {summary: string; pitfalls: string[]} | null}[];
  summary_count: number; next_offset: number | null;
  capabilities: {task_id: string; installation_id: string; lean?: {availability: string; toolchain?: string; proof_status: string}; knowledge?: {status: string}}[]};

export function ExecutionDetails({kind, id, refreshKey}: {kind: 'projects' | 'works'; id: string; refreshKey?: string | number}) {
  const word = useExecutionWords();
  const generation = useRef(0);
  const [data, setData] = useState<ExecutionView | null>(null), [error, setError] = useState(''), [loading, setLoading] = useState(false);
  useEffect(() => {
    let active = true; generation.current++; setLoading(false); setData(null); setError('');
    api<ExecutionView>(kind + '/' + encodeURIComponent(id) + '/execution').then((value) => { if (active) setData(value); }).catch((e) => { if (active) setError(e.message); });
    return () => { active = false; generation.current++; };
  }, [kind, id, refreshKey]);
  const [older, setOlder] = useState<ExecutionView['summaries']>([]);
  useEffect(() => setOlder([]), [kind, id, refreshKey]);
  if (error) return <p role="status" className="text-xs text-warn">{error}</p>;
  if (!data) return <p className="text-xs text-muted">{word('正在读取用量与总结…', 'Loading usage and outcomes…')}</p>;
  const template = templates.find((t) => t[0] === data.configuration.template_id) || templates[0];
  const seconds = (value: number | null | undefined) => value == null ? '—' : Math.round(value).toLocaleString() + ' s';
  const roleName = (role: string) => word(({owner:'负责人',review:'审核',expert:'专业执行',research:'探索',verify:'核查',integrate:'整合',solve:'协调',compaction:'上下文压缩'} as Record<string,string>)[role] || role, role);
  return <section className="mt-4 min-w-0 break-words border-t border-line pt-3" data-execution-details>
    <h4 className="font-medium">{word('执行与积累', 'Execution and learning')}</h4>
    <p className="mt-1 text-sm">{word(template[1], template[2])}{data.configuration.lean_enabled ? ' · Lean' : ''}</p>
    <div className="my-3 grid grid-cols-2 gap-2 rounded-lg bg-surface p-3">
      <div><strong>{data.usage.events ? data.usage.known_tokens.toLocaleString() : '—'}</strong><p className="text-xs text-muted">{word('已报告 Token', 'Reported tokens')}</p></div>
      <div><strong>{data.usage.events ? Math.round(data.usage.active_seconds).toLocaleString() + ' s' : '—'}</strong><p className="text-xs text-muted">{word('累计调用时间', 'Summed call time')}</p></div>
    </div>
    <p className="text-xs text-muted">{!data.usage.events ? word('尚无计量记录', 'No measurements yet') : data.usage.unknown_events ? word('部分覆盖：', 'Partial coverage: ') + data.usage.unknown_events + word(' 次调用用量不完整。', ' calls have incomplete usage.') : word('已记录调用均有用量回报。', 'All recorded calls reported usage.')}</p>
    {data.unattributed_routing_usage.events ? <p className="mt-1 text-xs text-muted">{word('入口路由另计于服务：', 'Service routing, counted separately: ')}{data.unattributed_routing_usage.known_tokens.toLocaleString()} Token{data.unattributed_routing_usage.unknown_events ? ' · ' + word('部分覆盖', 'partial') : ''}{word('。尚未确定工作归属，不计入本项目预算。', '. Work not yet identified; excluded from this project budget.')}</p> : null}
    {data.configuration.budget.token_limit ? <p className="mt-1 text-xs">{word('Token 软上限：', 'Soft token limit: ')}{data.configuration.budget.token_limit.toLocaleString()}</p> : null}
    <details className="mt-3"><summary>{word('用量来源', 'Usage sources')}</summary>{data.usage_breakdown.map((value, index) => <div key={index} className="mt-2 text-xs">
      <p>{value.installation_id || word('负责人协调', 'Planner')} · {roleName(value.purpose)}: {value.known_tokens.toLocaleString()} Token · {seconds(value.active_seconds)}{value.unknown_events ? ' · ' + word('部分覆盖', 'partial') : ''}</p>
      {value.reported_models.length ? <p className="text-muted">{value.reported_models.join(', ')}</p> : value.requested_model ? <p className="text-muted">{word('请求模型：', 'Requested model: ')}{value.requested_model}</p> : null}
    </div>)}</details>
    <details className="mt-3"><summary>{word('执行明细', 'Task measurements')} · {data.task_count}</summary>
      <p className="mt-1 text-xs text-muted">{word('历时含排队和等待授权；原生运行时间来自设备回执，累计调用时间会相加。', 'Elapsed time includes queue and approval waits. Native run time comes from the device receipt; summed call time adds overlapping calls.')}</p>
      {data.task_measurements.map((task) => <div key={task.task_id} className="mt-2 rounded border border-line p-2 text-xs">
        <p>{task.installation_id} · {roleName(task.role)} · {word(({succeeded:'已执行',failed:'失败',cancelled:'已取消',unknown:'尚未确认',queued:'排队中',awaiting_approval:'等待授权',starting:'正在启动',running:'执行中',cancel_requested:'正在停止'} as Record<string,string>)[task.status] || task.status, task.status)}</p>
        <p>{word('历时', 'Elapsed')} {seconds(task.timing.wall_seconds)} · {word('排队', 'Queue')} {seconds(task.timing.queue_seconds)} · {word('等待授权', 'Approval wait')} {seconds(task.timing.approval_wait_seconds)}</p>
        <p>{word('原生运行', 'Native run')} {seconds(task.native_duration_seconds)} · {task.measured?.total_tokens == null ? '—' : task.measured.total_tokens.toLocaleString()} Token{task.measured?.coverage !== 'reported' ? ' · ' + word('用量未完整确认', 'Incomplete usage') : ''}</p>
      </div>)}
      {data.task_count > data.task_measurements.length ? <p className="mt-1 text-xs text-muted">{word('显示最近 20 次执行。', 'Showing the latest 20 tasks.')}</p> : null}
    </details>
    {data.capabilities.map((c) => <div key={c.task_id} className="mt-2 rounded border border-line p-2 text-xs">
      <p>{c.installation_id}</p>
      {c.lean ? <p>Lean · {c.lean.availability === 'available' ? word('可用', 'Available') : c.lean.availability === 'unavailable' ? word('不可用', 'Unavailable') : word('尚未确认', 'Unconfirmed')} · {word('证明结果请查看产物', 'See artifacts for proof results')}{c.lean.toolchain ? ' · ' + c.lean.toolchain : ''}</p> : null}
      {c.knowledge ? <p>{word('已向执行器传递知识连接；查询与来源见任务产物。', 'Knowledge connection passed to executor; see artifacts for queries and sources.')}</p> : null}
      {!c.lean && !c.knowledge ? <p>{word('等待执行器回报所选能力', 'Awaiting executor capability report')}</p> : null}
    </div>)}
    <h5 className="mt-4 text-sm font-medium">{word('任务总结与防坑', 'Outcomes and lessons')} · {data.summary_count}</h5>
    {!data.summary_count ? <p className="mt-1 text-xs text-muted">{word('任务结束或回复交付后自动留下记录。', 'Records appear when tasks finish or replies are delivered.')}</p> : null}
    {[...data.summaries, ...older].map((s) => <details key={s.id} className="mt-2 rounded-lg border border-line p-2">
      <summary className="cursor-pointer text-sm"><span className="mr-2 text-xs text-muted">{new Date(s.created * 1000).toLocaleDateString()}</span>{(s.assessment?.summary || s.summary).slice(0, 80) || word('任务结果', 'Task outcome')}</summary>
      <p className="mt-2 whitespace-pre-wrap text-sm">{s.assessment?.summary || s.summary}</p>
      {s.observed_errors.map((err) => <p key={err} className="mt-1 text-xs text-warn">{err}</p>)}
      {s.assessment?.pitfalls.length ? <ul className="mt-2 list-disc pl-4 text-xs">{s.assessment.pitfalls.map((p, i) => <li key={i}>{p}</li>)}</ul> : <p className="mt-2 text-xs text-muted">{s.semantic_status === 'not_assessed' ? word('已保留事实，防坑项尚未归纳。', 'Facts recorded; lessons not assessed yet.') : word('无新增防坑项。', 'No new lessons reported.')}</p>}
    </details>)}
    {data.next_offset != null ? <button type="button" className="mt-2 text-xs text-brand" disabled={loading} onClick={async () => {
      const requestGeneration = generation.current;
      setLoading(true);
      try { const page = await api<ExecutionView>(kind + '/' + encodeURIComponent(id) + '/execution?offset=' + data.next_offset); if (requestGeneration !== generation.current) return; setOlder((old) => [...old, ...page.summaries]); setData((old) => old ? {...old, next_offset: page.next_offset} : old); }
      catch (e: any) { if (requestGeneration === generation.current) setError(e.message); } finally { if (requestGeneration === generation.current) setLoading(false); }
    }}>{word('查看更早记录', 'Load earlier records')}</button> : null}
  </section>;
}
