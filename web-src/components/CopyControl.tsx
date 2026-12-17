import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {COPY_FEEDBACK_MS} from '../pure';

export function CopyControl({text, label, kind}: {text: string; label: string; kind: 'user' | 'msg' | 'code'}) {
  const {t} = useTranslation();
  const [feedback, setFeedback] = useState<{copied: boolean} | null>(null);
  useEffect(() => {
    if (!feedback) return;
    const timer = window.setTimeout(() => setFeedback(null), COPY_FEEDBACK_MS);
    return () => window.clearTimeout(timer);
  }, [feedback]);
  return <>
    <button type="button" data-testid={kind + '-copy'} data-copied={feedback?.copied ? 'true' : 'false'}
      aria-label={label} className={feedback?.copied ? 'msg-action text-good' : 'msg-action text-muted hover:text-ink'}
      onClick={async () => {
        try { await navigator.clipboard.writeText(text); setFeedback({copied: true}); }
        catch { setFeedback({copied: false}); }
      }}>{feedback?.copied ? '✓' : label}</button>
    {feedback && !feedback.copied ? <span role="status" className="text-xs text-warn">{t('msg.copyFailed')}</span> : null}
  </>;
}
