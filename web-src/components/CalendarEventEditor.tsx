import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {CalendarEvent} from '../types';
import {api, ApiError} from '../api';
import {friendlyError} from '../display';
import {Modal} from './Modal';

export function CalendarEventEditor({store, date, event, onClose, projectOptions}: {store: Store; date: string; event?: CalendarEvent; onClose: () => void; projectOptions?: {id:string;title:string}[]}) {
  const {t} = useTranslation();
  const titleInput = useRef<HTMLInputElement>(null);
  useEffect(() => {titleInput.current?.focus();}, []);
  const [title, setTitle] = useState(event?.title || '');
  const [allDay, setAllDay] = useState(event?.all_day ?? true);
  const [start, setStart] = useState(event?.start || date);
  const [end, setEnd] = useState(event?.end || date);
  const [description, setDescription] = useState(event?.description || '');
  const [projectId, setProjectId] = useState(event?.project_id || '');
  const [busy, setBusy] = useState(false);
  const [unconfirmedCreate, setUnconfirmedCreate] = useState(false);
  const fieldsDisabled = busy || unconfirmedCreate;
  const pending = useRef(false);
  const [error, setError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const keys = useRef(new Map<string, string>());
  const projects = projectOptions || store.snapshot?.projects || [];
  const close = () => {
    if (pending.current) return;
    if (unconfirmedCreate) {store.setNotice(t('calendar.unconfirmed')); void store.refresh('snapshot');}
    onClose();
  };
  const submit = async (remove = false) => {
    if (pending.current) return;
    if (!remove && (!title.trim() || !start || !end || end < start || (!allDay && end === start))) {
      setError(t('calendar.invalid')); return;
    }
    const body = remove ? {revision: event!.revision} : {title: title.trim(), description, all_day: allDay,
      start, end, project_id: projectId || null, ...(event ? {revision: event.revision} : {})};
    const path = 'calendar-events' + (event ? '/' + event.id : '') + (remove ? '/delete' : '');
    const signature = path + JSON.stringify(body);
    if (!keys.current.has(signature)) keys.current.set(signature, crypto.randomUUID());
    pending.current = true; setBusy(true); setError('');
    try {
      await api(path, body, keys.current.get(signature));
      await store.refresh('snapshot');
      onClose();
    } catch (e) {
      if (!event && !(e instanceof ApiError && e.status < 500)) {
        // The server may already have committed. Keep the exact payload/key
        // for reconciliation instead of allowing a changed draft to create twice.
        setUnconfirmedCreate(true); setError(t('calendar.unconfirmed')); void store.refresh('snapshot');
      } else if (e instanceof ApiError && (e.status === 409 || e.status === 404)) {
        setError(t('calendar.conflict')); void store.refresh('snapshot');
      } else setError(e instanceof ApiError && e.status === 400 ? t('calendar.invalid') : friendlyError(e));
    } finally {pending.current = false; setBusy(false);}
  };
  const toggleAllDay = (value: boolean) => {
    setAllDay(value);
    setStart(value ? start.slice(0, 10) : start.slice(0, 10) + 'T09:00');
    setEnd(value ? end.slice(0, 10) : end.slice(0, 10) + 'T10:00');
  };
  return <Modal id="calendar-event-editor" title={t(event ? 'calendar.editEvent' : 'calendar.newEvent')} onClose={close} className="calendar-event-modal">
    <div className="mb-4 flex items-center justify-between gap-3">
      <h3 className="font-semibold">{t(event ? 'calendar.editEvent' : 'calendar.newEvent')}</h3>
      <button type="button" disabled={busy} aria-label={t('calendar.close')} className="rounded-lg px-3 py-1 text-lg" onClick={close}>×</button>
    </div>
    <form onSubmit={e => {e.preventDefault(); void submit();}} className="space-y-3">
      <label className="calendar-field">{t('calendar.title')}<input ref={titleInput} required maxLength={200} value={title} onChange={e => setTitle(e.target.value)} disabled={fieldsDisabled} /></label>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <label className="flex items-center gap-2"><input type="checkbox" checked={allDay} disabled={fieldsDisabled} onChange={e => toggleAllDay(e.target.checked)} />{t('calendar.allDay')}</label>
        <span className="text-xs text-muted">{t('calendar.timezone')}</span>
      </div>
      <div className="calendar-event-times">
        <label className="calendar-field">{t('calendar.start')}<input type={allDay ? 'date' : 'datetime-local'} required min={allDay ? '0001-01-01' : '0001-01-01T00:00'} max={allDay ? '9999-12-31' : '9999-12-31T23:59'} value={start} disabled={fieldsDisabled} onChange={e => setStart(e.target.value)} /></label>
        <label className="calendar-field">{t(allDay ? 'calendar.endDate' : 'calendar.end')}<input type={allDay ? 'date' : 'datetime-local'} required min={start} max={allDay ? '9999-12-31' : '9999-12-31T23:59'} value={end} disabled={fieldsDisabled} onChange={e => setEnd(e.target.value)} /></label>
      </div>
      <label className="calendar-field">{t('calendar.project')}<select aria-label={t('calendar.project')} value={projectId} disabled={fieldsDisabled} onChange={e => setProjectId(e.target.value)}>
        <option value="">{t('calendar.noProject')}</option>
        {projects.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}
      </select></label>
      <label className="calendar-field">{t('calendar.notes')}<textarea aria-label={t('calendar.notes')} rows={3} maxLength={4000} disabled={fieldsDisabled} value={description} onChange={e => setDescription(e.target.value)} /></label>
      {error ? <p role="alert" className="text-sm text-warn">{error}</p> : null}
      {deleting ? <div className="rounded-lg border border-warn p-3 text-sm">
        <p>{t('calendar.deletePrompt')}</p>
        <div className="mt-2 flex gap-3"><button type="button" className="text-warn" disabled={busy} onClick={() => void submit(true)}>{t('calendar.confirmDelete')}</button>
          <button type="button" disabled={busy} onClick={() => setDeleting(false)}>{t('calendar.cancel')}</button></div>
      </div> : null}
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
        <button type="submit" disabled={busy || deleting} className="rounded-lg bg-brand px-4 py-2 text-white disabled:opacity-50">{t(busy ? 'calendar.saving' : unconfirmedCreate ? 'calendar.retry' : 'calendar.save')}</button>
        <button type="button" disabled={busy} className="rounded-lg border border-line px-4 py-2" onClick={close}>{t('calendar.cancel')}</button>
        {event ? <button type="button" disabled={busy} className="ml-auto text-sm text-warn" onClick={() => setDeleting(true)}>{t('calendar.delete')}</button> : null}
      </div>
    </form>
  </Modal>;
}
