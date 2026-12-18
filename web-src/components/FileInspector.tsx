import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Artifact} from '../types';
import {ReviewDialog} from './ReviewDialog';
import {api, InvalidResponse} from '../api';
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
        <button type="button" className="rounded-lg border border-line px-2 py-1 text-xs" onClick={() => setCopying(true)}>{t('workpane.copyToHost')}</button>
        {copying && <CopyDialog file={file} store={store} close={() => setCopying(false)} />}
      </div>
    </div>
  </div>;
  return narrow || forceModal
    ? <Modal id="file-preview-drawer" title={t('filePreview.title')} onClose={close} className="file-preview-drawer">{content}</Modal>
    : <aside className="flex w-72 shrink-0 flex-col border-l border-line bg-raised" aria-label={t('filePreview.title')}>{content}</aside>;
}

function CopyDialog({file, store, close}: {file: Artifact; store: Store; close: () => void}) {
  const {t} = useTranslation();
  const [hostId, setHostId] = useState('');
  const [path, setPath] = useState('');
  const targets = (store.snapshot?.hosts || []).filter(host => {
    if (host.id === file.host_id) return false;
    if (host.transport === 'local') return true;
    const device = store.snapshot?.devices?.find(d => d.id === host.id);
    return host.transport === 'connector' && device?.online && !device.revoked && device.allow_file_receive === true;
  });
  const target = targets.find(h => h.id === hostId);
  const destination = path.trim();
  const windows = /^[a-z]:[\\/]/i.test(destination);
  const os = target?.os?.trim().toLowerCase();
  const absolute = !os ? windows || destination.startsWith('/') :
    ['windows', 'win32', 'win', 'cygwin', 'msys'].includes(os) ? windows : destination.startsWith('/');
  const valid = absolute && !/[\x00-\x1f]|[\\/]$/.test(destination) && !destination.split(/[\\/]/).some(p => p === '..' || p === '.');
  const submit = async () => {
    const result = await api<Artifact>('artifacts/' + encodeURIComponent(file.id) + '/copy', {host_id: hostId, path: destination});
    if (!result.id || result.source !== file.id || result.host_id !== hostId || !result.path) throw new InvalidResponse();
    store.setNotice(t('filePreview.copied'));
  };
  return <ReviewDialog title={t('workpane.copyToHost')} question={t('workpane.copyReview')}
    valid={!!target && valid} submit={submit} close={close}>
    <p className="break-all">{artifactFileName(file)}</p>
    <label className="block">{t('workpane.targetHostPrompt')}
      <select autoFocus value={target ? hostId : ''} onChange={e => {setHostId(e.target.value); setPath('');}} className="mt-1 block w-full rounded-lg border border-line p-2 text-base">
        <option value="" disabled>—</option>
        {targets.map(h => <option key={h.id} value={h.id}>{h.name ? h.name + ' · ' : ''}{h.id}</option>)}
      </select>
    </label>
    {!targets.length && <p role="status">{t('workpane.noCopyTarget')}</p>}
    <label className="block">{t('workpane.targetPathPrompt')}
      <input value={path} onChange={e => setPath(e.target.value)} autoComplete="off" spellCheck={false}
        className="mt-1 block w-full rounded-lg border border-line p-2 text-base" />
    </label>
    {path && !valid && <p role="alert">{t('workpane.invalidCopyPath')}</p>}
    {target && valid && <p className="break-all">{target.id} · {destination}</p>}
  </ReviewDialog>;
}
