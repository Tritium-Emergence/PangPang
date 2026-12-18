import {useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {CalendarEvent} from '../types';
import {addDays, addMonths, calendarGrid, dateInZone, dateLabel, eventsOnDay, isCalendarMonth, mondayIndex} from '../projectCalendar';
import {PROJECT_STATUS_LABEL_KEY, type ProjectStatus} from '../projectStatus';
import {CalendarEventEditor} from './CalendarEventEditor';
import {Modal} from './Modal';

const tones: Record<ProjectStatus, string> = {进行中:'active', 暂停:'paused', 阻塞:'blocked', 完成:'done', 归档:'archived'};

export function ProjectCalendar({store}: {store: Store}) {
  const {t, i18n} = useTranslation();
  const [today, setToday] = useState(() => dateInZone(Date.now()));
  useEffect(() => {
    const timer = window.setInterval(() => setToday(dateInZone(Date.now())), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const [month, setMonth] = useState(() => today.slice(0, 7));
  const [selected, setSelectedDate] = useState(today);
  const focusDate = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (focusDate.current) {
      document.querySelector<HTMLButtonElement>('[data-calendar-date="' + focusDate.current + '"]')?.focus();
      focusDate.current = null;
    }
  }, [month, selected]);
  const [editor, setEditor] = useState<{date: string; event?: CalendarEvent} | null>(null);
  const [agendaDate, setAgendaDate] = useState<string | null>(null);
  const events = store.snapshot!.calendar_events || [];
  const available = store.snapshot!.calendar_events !== undefined;
  const grid = calendarGrid(store.snapshot!.projects || [], today, month);
  const locale = i18n.resolvedLanguage || 'zh-CN';
  const previous = addMonths(month, -1), next = addMonths(month, 1);
  const weekdays = t('overview.weekdays').split(' ');
  const openProject = (id: string) => {store.selectProject(id); store.gotoChat();};
  const create = (date: string) => {
    if (!available) return;
    setSelectedDate(date); setEditor({date});
  };
  const chooseMonth = (value: string) => {
    if (!isCalendarMonth(value)) return;
    setMonth(value); setSelectedDate(value === today.slice(0, 7) ? today : value + '-01');
  };
  const moveDay = (event: KeyboardEvent<HTMLButtonElement>, date: string) => {
    const delta: Record<string, number> = {ArrowLeft:-1, ArrowRight:1, ArrowUp:-7, ArrowDown:7, Home:-mondayIndex(date), End:6-mondayIndex(date)};
    if (!(event.key in delta)) return;
    event.preventDefault();
    const destination = addDays(date, delta[event.key]);
    if (!destination) return;
    focusDate.current = destination;
    setSelectedDate(destination); setMonth(destination.slice(0, 7));
  };
  const eventTime = (event: CalendarEvent) => event.all_day ? t('calendar.allDay')
    : event.start.slice(0, 10) === event.end.slice(0, 10) ? event.start.slice(11) + '–' + event.end.slice(11)
      : event.start.replace('T', ' ') + ' – ' + event.end.replace('T', ' ');
  const agendaEvents = agendaDate ? eventsOnDay(events, agendaDate) : [];
  const agendaProjects = grid.find(day => day.date === agendaDate)?.cards || [];
  return <section id="overview-calendar" className="project-calendar mt-5" aria-label={t('overview.calendar')}>
    <div className="calendar-heading">
      <div><h4 className="font-semibold">{t('overview.calendar')}</h4><p className="text-xs text-muted">{t('calendar.todayDate', {date: dateLabel(today, locale)})}</p></div>
      <button type="button" disabled={!available} onClick={event => {event.currentTarget.focus(); create(selected);}} className="rounded-lg bg-brand px-3 py-2 text-sm text-white disabled:opacity-40">+ {t('calendar.newEvent')}</button>
    </div>
    <div className="calendar-toolbar">
      <div className="flex min-w-0 items-center gap-1">
        <button type="button" className="calendar-nav" aria-label={t('overview.previousMonth')} disabled={!previous} onClick={() => chooseMonth(previous)}>‹</button>
        <input type="month" aria-label={t('overview.chooseMonth')} min="0001-01" max="9999-12" value={month} onChange={e => chooseMonth(e.target.value)} className="min-w-0 rounded-lg border border-line bg-surface px-2 py-1 text-sm" />
        <button type="button" className="calendar-nav" aria-label={t('overview.nextMonth')} disabled={!next} onClick={() => chooseMonth(next)}>›</button>
        <button type="button" className="calendar-nav px-2 text-xs" onClick={() => chooseMonth(today.slice(0, 7))}>{t('overview.today')}</button>
      </div>
      <p className="text-xs text-muted">{t(available ? 'calendar.hint' : 'calendar.unavailable')}</p>
    </div>
    <table className="calendar-grid" aria-label={dateLabel(month + '-01', locale, true)}>
      <thead><tr>{weekdays.map((label, i) => <th key={i} scope="col">{label}</th>)}</tr></thead>
      <tbody>{Array.from({length:grid.length / 7}, (_, week) => <tr key={week}>
        {grid.slice(week * 7, week * 7 + 7).map((day, index) => {
          const dayEvents = eventsOnDay(events, day.date), total = dayEvents.length + day.cards.length;
          return day.date ? <td key={day.date} data-calendar-day={day.date} data-today={day.today || undefined}
            data-selected={day.date === selected || undefined} data-outside={!day.inMonth || undefined}>
            <div className="calendar-cell" onClick={() => {document.querySelector<HTMLButtonElement>('[data-calendar-date="' + day.date + '"]')?.focus(); create(day.date);}}>
              <div className="calendar-cell-head">
                <button type="button" className="calendar-date" data-calendar-date={day.date} disabled={!available}
                  aria-label={t('calendar.createOnDay', {date:dateLabel(day.date, locale)})} aria-current={day.today ? 'date' : undefined}
                  tabIndex={day.date === selected ? 0 : -1} onKeyDown={event => moveDay(event, day.date)}>
                  <span className={day.today ? 'calendar-number is-today' : 'calendar-number'}>{Number(day.date.slice(8))}</span>
                  {day.today ? <span className="calendar-today-label">{t('overview.today')}</span> : null}
                </button>
                {total ? <button type="button" className="calendar-count" data-calendar-count={day.date} aria-label={t('calendar.showDay', {date:dateLabel(day.date, locale), count:total})}
                  onClick={event => {event.stopPropagation(); event.currentTarget.focus(); setSelectedDate(day.date); setAgendaDate(day.date);}}>{t('calendar.count', {count:total})}</button> : null}
              </div>
              <div className="calendar-cards">
                {dayEvents.slice(0, 2).map(event => <button key={event.id} type="button" className="calendar-event-chip" data-calendar-event={event.id} title={eventTime(event) + ' · ' + event.title}
                  onClick={e => {e.stopPropagation(); e.currentTarget.focus(); setSelectedDate(day.date); setEditor({date:day.date, event});}}>
                  {!event.all_day ? <span>{event.start.slice(0, 10) === day.date ? event.start.slice(11) : t('calendar.continues')} </span> : null}{event.title}
                </button>)}
                {day.cards.slice(0, Math.max(0, 2 - dayEvents.length)).map(({project, status}) => <button key={project.id} type="button" data-calendar-project={project.id}
                  className={'calendar-event-chip calendar-tone-' + tones[status]} title={t('calendar.projectDate') + ' · ' + project.title + ' · ' + t(PROJECT_STATUS_LABEL_KEY[status])}
                  onClick={event => {event.stopPropagation(); openProject(project.id);}}>{t('calendar.projectMarker')} · {project.title}</button>)}
              </div>
            </div>
          </td> : <td key={'blank-' + index} aria-hidden="true" />;
        })}
      </tr>)}</tbody>
    </table>
    {agendaDate ? <Modal id="calendar-day-detail" title={dateLabel(agendaDate, locale)} onClose={() => setAgendaDate(null)} className="calendar-event-modal">
      <div className="mb-3 flex items-center justify-between gap-3"><h3 className="font-semibold">{dateLabel(agendaDate, locale)}</h3><button type="button" aria-label={t('calendar.close')} onClick={() => setAgendaDate(null)}>×</button></div>
      <ul className="space-y-2">{agendaEvents.map(event => <li key={event.id}><button type="button" className="calendar-agenda-event" data-calendar-agenda-event={event.id} onClick={e => {e.currentTarget.focus(); setEditor({date:agendaDate, event});}}>
        <span className="block text-xs text-muted">{eventTime(event)}</span><span className="break-words font-medium">{event.title}</span>
      </button></li>)}{agendaProjects.map(({project, status}) => <li key={project.id}><button type="button" className="calendar-agenda-event" data-calendar-agenda-project={project.id} onClick={() => openProject(project.id)}>
        <span className="block text-xs text-muted">{t('calendar.projectDate')} · {t(PROJECT_STATUS_LABEL_KEY[status])}</span><span className="break-words font-medium">{project.title}</span>
      </button></li>)}</ul>
      {!agendaEvents.length && !agendaProjects.length ? <p className="text-sm text-muted">{t('calendar.emptyDay')}</p> : null}
      <button type="button" disabled={!available} className="mt-4 rounded-lg bg-brand px-3 py-2 text-white" onClick={event => {event.currentTarget.focus(); create(agendaDate);}}>+ {t('calendar.newEvent')}</button>
    </Modal> : null}
    {editor ? <CalendarEventEditor store={store} date={editor.date} event={editor.event} onClose={() => setEditor(null)} /> : null}
  </section>;
}
