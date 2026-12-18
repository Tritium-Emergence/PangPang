import {useRef, useState, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {ApiError} from '../api';
import {friendlyError} from '../display';
import {Modal} from './Modal';

// Freeze the inputs during review. Only a definite rejection returns to editing.
// An unreadable response may follow a completed write, so never replay it.
export function ReviewDialog({title, question, valid, children, submit, close}: {
  title: string; question: string; valid: boolean; children: ReactNode;
  submit: () => Promise<void>; close: () => void;
}) {
  const {t} = useTranslation();
  const [step, setStep] = useState<'edit' | 'review' | 'sending' | 'unknown'>('edit');
  const [error, setError] = useState('');
  const busy = useRef(false);
  const dismiss = () => { if (!busy.current) close(); };
  const send = async () => {
    if (!valid || step !== 'review' || busy.current) return;
    busy.current = true;
    setStep('sending');
    try {
      await submit();
      close();
    } catch (e) {
      const rejected = e instanceof ApiError && e.status >= 400 && e.status < 500 &&
        !['connector_operation_pending', 'transfer_digest_mismatch'].includes(e.code);
      setError(rejected ? friendlyError(e) : t('workpane.actionUnconfirmed'));
      setStep(rejected ? 'edit' : 'unknown');
    } finally { busy.current = false; }
  };
  return <Modal id="action-review" title={title} onClose={dismiss} className="settings-modal">
    <h2 className="mb-3 font-semibold">{title}</h2>
    <fieldset disabled={step !== 'edit'} className="min-w-0 space-y-3 break-words text-sm">{children}</fieldset>
    {step === 'review' && <p role="status" className="mt-3 break-words text-warn">{question}</p>}
    {error && <p role="alert" className="mt-3 break-words text-warn">{error}</p>}
    <div className="mt-4 flex flex-wrap gap-2">
      <button type="button" disabled={step === 'sending'} className="rounded-lg border border-line px-3 py-2" onClick={dismiss}>{t(step === 'unknown' ? 'workpane.close' : 'workpane.cancel')}</button>
      {step === 'review' && <button type="button" className="px-2" onClick={() => setStep('edit')}>{t('workpane.editAction')}</button>}
      {step === 'edit' ? <button key="review" type="button" className="rounded-lg bg-brand px-3 py-2 text-white disabled:opacity-50" disabled={!valid}
        onClick={() => {setError(''); setStep('review');}}>{t('workpane.reviewAction')}</button>
        : step !== 'unknown' && <button key="send" type="button" disabled={!valid || step === 'sending'} className="rounded-lg bg-brand px-3 py-2 text-white disabled:opacity-50"
          onClick={send}>{t(step === 'sending' ? 'workpane.submittingAction' : 'workpane.confirmAction')}</button>}
    </div>
  </Modal>;
}
