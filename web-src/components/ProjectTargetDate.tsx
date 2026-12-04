import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Project} from '../types';
import {api} from '../api';
import {friendlyError} from '../display';
import {isTargetDate} from '../projectCalendar';

// User-only target date on the project page. The input's value is the stored
// YYYY-MM-DD string as-is; clearing the input or pressing 清除 sends null.
export function ProjectTargetDate({project, store}: {project: Project; store: Store}) {
  const {t} = useTranslation();
  const [busy, setBusy] = useState(false);
  const value = isTargetDate(project.target_date) ? project.target_date : '';
  const save = async (target_date: string | null) => {
    if (busy || (target_date || '') === value) return;
    setBusy(true);
    try {
      await api(`projects/${project.id}/target-date`, {target_date});
      await store.refresh();
    } catch (e: unknown) {
      store.setNotice(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <span id="project-target-date" className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
      <label className="flex items-center gap-1">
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
    </span>
  );
}
