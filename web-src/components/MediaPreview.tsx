import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Artifact} from '../types';
import {artifactFileName, mediaKind, safeUrl} from '../pure';
import {Modal} from './Modal';

export function ZoomImage({src, alt, className = '', onError}: {src: string; alt: string; className?: string; onError?: () => void}) {
  const {t} = useTranslation();
  const [open, setOpen] = useState(false);
  const url = safeUrl(src);
  if (!url) return null;
  return <>
    <button type="button" className="image-zoom" aria-label={t('media.zoom', {alt})} onClick={(event) => { event.currentTarget.focus(); setOpen(true); }}><img src={url} alt={alt} className={className} loading="lazy" onError={onError} /></button>
    {open ? <Modal id="lightbox" title={t('media.preview', {alt})} onClose={() => setOpen(false)} className="lightbox">
      <button type="button" className="lightbox-close" aria-label={t('media.closePreview')} onClick={() => setOpen(false)}>×</button>
      <img className="lightbox-img" src={url} alt={alt} />
    </Modal>: null}
  </>;
}

const TEXT_LIMIT = 256 * 1024;
const TEXT_EXT = /\.(txt|md|csv|tsv|json|jsonl|log|ya?ml|toml|ini|xml|svg|html?|css|[cm]?[jt]sx?|py|sql|sh|diff|patch)$/i;

function pdfInline(): boolean {
  return typeof navigator !== 'undefined' && navigator.pdfViewerEnabled === true;
}
function TextPreview({url, size}: {url: string; size?: number | null}) {
  const {t} = useTranslation();
  const [text, setText] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    if (size != null && size > TEXT_LIMIT) { setFailed(true); return; }
    void (async () => {
      const response = await fetch(url, {credentials: 'same-origin', signal: abort.signal});
      if (!response.ok || !response.body) throw new Error('unavailable');
      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8', {fatal: true});
      let length = 0, content = '';
      try {
        while (true) {
          const {value, done} = await reader.read();
          if (done) break;
          length += value.byteLength;
          if (length > TEXT_LIMIT || value.includes(0)) throw new Error("unreadable");
          content += decoder.decode(value, {stream: true});
        }
        content += decoder.decode();
      } finally { await reader.cancel(); }
      if (!abort.signal.aborted) setText(content);
    })().catch(() => { if (!abort.signal.aborted) setFailed(true); });
    return () => abort.abort();
  }, [url, size]);
  return failed ? <p className="text-sm text-muted">{t('filePreview.downloadView')}</p>
    : text === null ? <p className="text-sm text-muted">{t('file.loading')}</p>
    : <pre data-testid="document-preview" className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-surface p-3 text-xs">{text}</pre>;
}

// Media is mounted only in the file inspector. File content is untrusted;
// text is escaped by React, with a bounded read and no active document frame.
export function MediaPreview({artifact}: {artifact: Artifact}) {
  const {t} = useTranslation();
  const [failed, setFailed] = useState(false);
  const name = artifactFileName(artifact);
  const url = `/api/v1/artifacts/${encodeURIComponent(artifact.id)}?download=1`;
  const kind = mediaKind(name), big = artifact.size != null && artifact.size > 8 * 1024 * 1024;
  const download = <a className="media-fallback text-brand" href={url} download={name}>{t('media.download', {name})}</a>;
  const ext = name.split('.').pop()?.toLowerCase() || '';
  // These extensions are forced attachments. Do not mount a media element that will error.
  if (ext === 'mov' || ext === 'm4a' || kind === 'other') {
    if (ext === 'pdf' && pdfInline()) return <div className="media-preview">
      <object data={url} type="application/pdf" className="media-pdf" aria-label={name}>
        <p className="p-3 text-sm text-muted">{t('filePreview.downloadView')}</p>
      </object>
      <div className="media-cap text-xs">{download}</div>
    </div>;
    return <div className="space-y-3">
      {ext !== 'mov' && ext !== 'm4a' && TEXT_EXT.test(name)
        ? <TextPreview url={url} size={artifact.size} />
        : <p className="text-sm text-muted">{t('filePreview.downloadView')}</p>}
      {download}
    </div>;
  }
  return <div className={`media-preview ${big ? 'media-toobig': failed ? 'media-error': ''}`}>
    {big || failed ? <p className="p-3 text-sm text-muted">{big ? t('media.tooBig'): t('media.loadFailed')}</p>:
      kind === 'image' ? <ZoomImage src={url} alt={name} className="media-img" onError={() => setFailed(true)} />:
      kind === 'video' ? <video className="media-video" src={url} controls preload="metadata" onError={() => setFailed(true)} />:
      <audio className="media-audio" src={url} controls preload="metadata" onError={() => setFailed(true)} />}
    <div className="media-cap text-xs">{download}</div>
  </div>;
}
