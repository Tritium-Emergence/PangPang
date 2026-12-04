import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Project} from '../types';
import {friendlyError} from '../display';
import {isTargetDate} from '../projectCalendar';

// User-only target date on the project page. The input's value is the stored
// YYYY-MM-DD string as-is; clearing the input or pressing 清除 sends null.
export function ProjectTargetDate({project, store}: {project: Project; store: Store}) {
  const {t} = useTranslation();
  const busy = store.savingProjectDates.has(project.id);
  const value = isTargetDate(project.target_date) ? project.target_date : '';
  const suggestion = store.projectDateSuggestion?.projectId === project.id ? store.projectDateSuggestion : null;
  const save = async (target_date: string | null) => {
    if (busy || (target_date || '') === value) return;
    const token = store.selectionToken();
    try {
      const saved = await store.saveProjectTargetDate(project.id, target_date);
      if (saved && suggestion) store.clearProjectDateSuggestion(suggestion);
    } catch (e: unknown) {
      if (store.selectionCurrent(token)) store.setNotice(friendlyError(e));
    }
  };
  return (
    <span id="project-target-date" className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
      <label className="flex items-center gap-1 whitespace-nowrap">
        {t('projectTargetDate.label')}
        <input
          type="date"
          value={value}
          disabled={busy}
          onChange={(e) => void save(e.target.value ? e.target.value : null)}
          className="rounded-lg border border-line bg-surface px-1.5 py-0.5 text-xs text-ink"
        />
      </label>
      {value ? (
        <button type="button" className="text-brand hover:underline" disabled={busy} onClick={() => void save(null)}>
          {t('projectTargetDate.clear')}
        </button>
      ) : null}
      {suggestion && isTargetDate(suggestion.date) && suggestion.date !== value ? <span className="flex flex-wrap items-center gap-2 rounded-lg border border-brand bg-surface px-2 py-1 text-ink">
        <button type="button" disabled={busy} className="text-brand hover:underline" onClick={() => void save(suggestion.date)}>
          {t('projectTargetDate.confirmDate', {date: suggestion.date})}
        </button>
        <button type="button" disabled={busy} onClick={() => store.clearProjectDateSuggestion(suggestion)}>{t('projectTargetDate.cancel')}</button>
      </span> : null}
    </span>
  );
}
