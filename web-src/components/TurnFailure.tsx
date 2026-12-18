import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Turn} from '../types';
import {api, InvalidResponse} from '../api';
import {friendlyError} from '../display';
import {ReviewDialog} from './ReviewDialog';

type RetryStatus = {turn_id: string; revision: number; eligible: boolean; reason?: string};

export function TurnFailure({turn, store, actorName}: {turn: Turn; store: Store; actorName?: string}) {
  const {t} = useTranslation();
  const [status, setStatus] = useState<RetryStatus | null>(null);
  const [review, setReview] = useState<RetryStatus | null>(null);
  const [error, setError] = useState('');
  const requestKey = useRef('');
  useEffect(() => {
    let active = true;
    setStatus(null); setReview(null); setError('');
    void api<RetryStatus>(`turns/${turn.id}/retry`).then(value => {
      if (!active) return;
      if (value.turn_id !== turn.id || typeof value.eligible !== 'boolean' || !Number.isSafeInteger(value.revision)) {
        throw new InvalidResponse();
      }
      setStatus(value);
    }).catch(e => { if (active) setError(friendlyError(e)); });
    return () => { active = false; };
  }, [turn.id, turn.revision]);
  return <div data-testid="turn-failure" className="my-3 rounded-lg border border-warn/40 p-3 text-sm">
    {actorName && <p className="mb-1 break-words font-semibold">{t('turnRetry.actor', {name: actorName})}</p>}
    <p role="status" className="break-words text-warn">{friendlyError(turn.error || 'model_request_failed', t)}</p>
    {error && <p role="alert" className="mt-2 break-words">{error}</p>}
    {status?.eligible ? <button type="button" className="mt-2 min-h-11 rounded border border-line px-3 py-2" onClick={() => {
      requestKey.current = crypto.randomUUID(); setReview(status);
    }}>{t('turnRetry.retry')}</button> : status && <p className="mt-2 text-muted">{
      status.reason === 'turn_retry_room_unsupported' ? t('errors.turn_retry_room_unsupported') : t('turnRetry.unavailable')
    }</p>}
    {review && <ReviewDialog title={t('turnRetry.retry')} question={t('turnRetry.confirm')} valid={true}
      close={() => setReview(null)} submit={async () => {
        const result = await api<Turn>(`turns/${review.turn_id}/retry`,
          {confirmed: true, revision: review.revision}, requestKey.current);
        if (result.id !== review.turn_id || result.status !== 'queued') throw new InvalidResponse();
        setStatus(null);
        await store.refresh('snapshot');
      }}>
      <p>{t('turnRetry.explain')}</p>
    </ReviewDialog>}
  </div>;
}
