import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Artifact} from '../types';
import {api} from '../api';
import {artifactFileName} from '../pure';
import {fileType} from '../fileDisplay';
import {fileSize, friendlyError} from '../display';
import {MediaPreview} from './MediaPreview';
import {Modal} from './Modal';

export function FileInspector({store, artifact, forceModal=false}: {store: Store; artifact: Artifact; forceModal?: boolean}) {
  const {t} = useTranslation();
  const [file, setFile] = useState(artifact);
  const [error, setError] = useState('');
  const [copying, setCopying] = useState(false);
  const [narrow, setNarrow] = useState(() => window.matchMedia('(max-width: 1023px)').matches);
  const close = () => store.setPreviewArtifact(null);
  useEffect(() => {
    if (narrow || forceModal) return;
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.querySelector('dialog[open]')) store.setPreviewArtifact(null);
    };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [narrow, forceModal, store.setPreviewArtifact]);
  useEffect(() => {
    const query = window.matchMedia('(max-width: 1023px)');
    const change = () => setNarrow(query.matches);
    query.addEventListener('change', change);
    return () => query.removeEventListener('change', change);
  }, []);
  useEffect(() => {
    let current = true;
    void api<Artifact>('artifacts/' + encodeURIComponent(artifact.id))
      .then((result) => { if (current) setFile(result); })
      .catch((err) => { if (current) setError(friendlyError(err)); });
    return () => { current = false; };
  }, [artifact.id]);
  const name = artifactFileName(file);
  const host = store.snapshot?.hosts.find((h) => h.id === file.host_id);
  const content = <div id="file-inspector" className="flex h-full min-h-0 flex-col" data-artifact={file.id}>
    <div className="flex items-center justify-between border-b border-line px-4 py-3">
      <h2 className="text-sm font-semibold">{t('filePreview.title')}</h2>
      <button type="button" autoFocus className="rounded px-2 py-1 text-lg" aria-label={t('filePreview.close')} onClick={close}>×</button>
    </div>
    <div className="min-h-0 flex-1 overflow-auto p-4">
      <h3 className="break-words font-medium">{name}</h3>
      <dl className="my-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted">{t('filePreview.type')}</dt><dd>{fileType(file)}</dd>
        <dt className="text-muted">{t('filePreview.size')}</dt><dd>{fileSize(file.size)}</dd>
        <dt className="text-muted">{t('filePreview.host')}</dt><dd className="break-all">{host?.name || file.host_id || t('filePreview.unknown')}</dd>
      </dl>
      {error ? <p role="status" className="mb-2 text-xs text-warn">{error}</p> : null}
      <MediaPreview key={file.id} artifact={file} />
      <div className="mt-4 flex flex-wrap gap-2">
        <button type="button" className="rounded-lg border border-line px-2 py-1 text-xs" onClick={() => {
          store.setAttached((prev) => prev.some((a) => a.id === file.id) ? prev : [...prev, {id: file.id, name}]);
          close();
          store.gotoChat();
        }}>{t('workpane.referenceInChat')}</button>
        <button type="button" className="rounded-lg border border-line px-2 py-1 text-xs disabled:opacity-50" disabled={copying} onClick={async () => {
          const hostId = prompt(t('workpane.targetHostPrompt'))?.trim();
          if (!hostId) return;
          const path = prompt(t('workpane.targetPathPrompt'))?.trim();
          if (!path) return;
          setCopying(true);
          try { await api('artifacts/' + encodeURIComponent(file.id) + '/copy', {host_id: hostId, path}); store.setNotice(t('filePreview.copied')); }
          catch (err) { store.setNotice(friendlyError(err)); }
          finally { setCopying(false); }
        }}>{t('workpane.copyToHost')}</button>
      </div>
    </div>
  </div>;
  return narrow || forceModal
    ? <Modal id="file-preview-drawer" title={t('filePreview.title')} onClose={close} className="file-preview-drawer">{content}</Modal>
    : <aside className="flex w-96 shrink-0 flex-col border-l border-line bg-raised" aria-label={t('filePreview.title')}>{content}</aside>;
}
