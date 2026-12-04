import {useEffect, useState, type KeyboardEvent} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import {addDays, addMonths, calendarGrid, dateInZone, dateLabel, isCalendarMonth, mondayIndex} from '../projectCalendar';
import {PROJECT_STATUS_LABEL_KEY, type ProjectStatus} from '../projectStatus';

const tones: Record<ProjectStatus, string> = {进行中: 'active', 暂停: 'paused', 阻塞: 'blocked', 完成: 'done', 归档: 'archived'};

function useDeploymentToday() {
  const [today, setToday] = useState(() => dateInZone(Date.now()));
  useEffect(() => {
    const timer = window.setInterval(() => setToday(dateInZone(Date.now())), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return today;
}

function openProjectRoom(store: Store, projectId: string, date?: string) {
  store.selectProject(projectId, date);
  (window as any).__gotoChat?.();
}

export function ProjectCalendar({store}: {store: Store}) {
  const {t, i18n} = useTranslation();
  const today = useDeploymentToday();
  const [month, setMonth] = useState(() => today.slice(0, 7));
  const [selected, setSelected] = useState(today);
  const [projectId, setProjectId] = useState('');
  const projects = store.snapshot!.projects || [];
  const grid = calendarGrid(projects, today, month);
  const agenda = grid.find((day) => day.date === selected)?.cards || [];
  const locale = i18n.resolvedLanguage || 'zh-CN';
  const previous = addMonths(month, -1), next = addMonths(month, 1);
  const weekdays = t('overview.weekdays').split(' ');
  const chooseDay = (date: string, focus = false) => {
    if (!date) return;
    setSelected(date);
    setMonth(date.slice(0, 7));
    if (focus) requestAnimationFrame(() => document.querySelector<HTMLButtonElement>('[data-calendar-date="' + date + '"]')?.focus());
  };
  const chooseMonth = (value: string) => {
    if (!isCalendarMonth(value)) return;
    setMonth(value);
    setSelected(value === today.slice(0, 7) ? today : value + '-01');
  };
  const moveDay = (event: KeyboardEvent<HTMLButtonElement>, date: string) => {
    const delta: Record<string, number> = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7,
      Home: -mondayIndex(date), End: 6 - mondayIndex(date)};
    if (!(event.key in delta)) return;
    event.preventDefault();
    const destination = addDays(date, delta[event.key]);
    if (!destination) return;
    chooseDay(destination, true);
  };
  return <section id="overview-calendar" className="project-calendar mt-5" aria-label={t('overview.calendar')}>
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h4 className="font-semibold">{t('overview.calendar')}</h4>
      <div className="calendar-toolbar flex items-center gap-1">
        <button type="button" className="calendar-nav" aria-label={t('overview.previousMonth')} disabled={!previous} onClick={() => chooseMonth(previous)}>‹</button>
        <input type="month" aria-label={t('overview.chooseMonth')} min="0001-01" max="9999-12"
          className="min-w-0 rounded-lg border border-line bg-surface px-2 py-1 text-sm" value={month} onChange={(e) => chooseMonth(e.target.value)} />
        <button type="button" className="calendar-nav" aria-label={t('overview.nextMonth')} disabled={!next} onClick={() => chooseMonth(next)}>›</button>
        <button type="button" className="calendar-nav px-2 text-xs" onClick={() => chooseDay(today)}>{t('overview.today')}</button>
      </div>
    </div>
    <p className="mb-2 text-xs text-muted">{t('overview.calendarHint')}</p>
    <table className="calendar-grid" aria-label={dateLabel(month + '-01', locale, true)}>
      <thead><tr>{weekdays.map((label, i) => <th key={i} scope="col">{label}</th>)}</tr></thead>
      <tbody>{Array.from({length: 6}, (_, week) => <tr key={week}>
        {grid.slice(week * 7, week * 7 + 7).map((day, index) => day.date ? <td
          key={day.date} data-calendar-day={day.date} data-today={day.today || undefined} data-selected={day.date === selected || undefined}
          data-outside={!day.inMonth || undefined}
          onClick={() => chooseDay(day.date, true)}>
          <button type="button" className="calendar-date" data-calendar-date={day.date}
            aria-label={t('overview.selectDay', {date: dateLabel(day.date, locale), count: day.cards.length})}
            aria-pressed={day.date === selected} aria-current={day.today ? 'date' : undefined}
            tabIndex={day.date === selected ? 0 : -1} onKeyDown={(event) => moveDay(event, day.date)}>
            <span className={day.today ? 'calendar-number is-today' : 'calendar-number'}>{Number(day.date.slice(8))}</span>
            {day.cards.length ? <span className="calendar-count">{day.cards.length}</span> : null}
          </button>
          <div className="calendar-cards">{day.cards.slice(0, 2).map(({project, status}) => <button
            key={project.id} type="button" data-calendar-project={project.id}
            title={project.title + ' · ' + t(PROJECT_STATUS_LABEL_KEY[status])}
            className={'calendar-project calendar-tone-' + tones[status]}
            onClick={(event) => { event.stopPropagation(); openProjectRoom(store, project.id); }}>
            <span className="block truncate font-medium">{project.title}</span>
            <span className="block truncate opacity-80" data-project-status={status}>{t(PROJECT_STATUS_LABEL_KEY[status])}</span>
          </button>)}</div>
          {day.cards.length > 2 ? <span className="calendar-more">{t('overview.moreProjects', {count: day.cards.length - 2})}</span> : null}
        </td> : <td key={'blank-' + index} aria-hidden="true" />)}
      </tr>)}</tbody>
    </table>
    <div id="calendar-day-detail" className="mt-3 rounded-xl border border-line bg-surface p-3" data-date={selected}>
      <h5 className="text-sm font-semibold">{dateLabel(selected, locale)}</h5>
      {agenda.length ? <ul className="mt-2 space-y-1">{agenda.map(({project, status}) => <li key={project.id}>
        <button type="button" data-calendar-agenda-project={project.id} className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-2 text-left text-sm hover:bg-raised"
          onClick={() => openProjectRoom(store, project.id)}>
          <span className="min-w-0 break-words">{project.title}</span>
          <span className={'calendar-status shrink-0 calendar-tone-' + tones[status]} data-project-status={status}>{t(PROJECT_STATUS_LABEL_KEY[status])}</span>
        </button>
      </li>)}</ul> : <p className="mt-2 text-sm text-muted">{t('overview.noProjectsOnDay')}</p>}
      {projects.length ? <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
        <select aria-label={t('overview.chooseProject')} value={projectId} onChange={(e) => setProjectId(e.target.value)} className="min-w-0 max-w-full rounded-lg border border-line bg-raised px-2 py-2 text-sm">
          <option value="">{t('overview.chooseProject')}</option>
          {projects.map((project) => <option key={project.id} value={project.id}>{project.title}</option>)}
        </select>
        <button type="button" disabled={!projects.some((project) => project.id === projectId)}
          className="rounded-lg border border-brand px-3 py-2 text-sm text-brand disabled:opacity-40"
          onClick={() => openProjectRoom(store, projectId, selected)}>{t('overview.scheduleProject')}</button>
      </div> : <p className="mt-3 text-xs text-muted">{t('overview.createProjectFirst')}</p>}
    </div>
  </section>;
}
