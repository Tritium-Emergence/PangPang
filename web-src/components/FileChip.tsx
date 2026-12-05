import type {Artifact} from '../types';
import {artifactFileName} from '../pure';
import {fileType} from '../fileDisplay';

export function FileChip({artifact, onOpen}: {artifact: Artifact; onOpen: (artifact: Artifact) => void}) {
  return <button type="button" data-file-chip={artifact.id}
    className="file-chip inline-flex max-w-full items-center gap-2 rounded-lg border border-line px-2.5 py-1.5 text-left text-sm hover:bg-surface"
    onClick={(event) => { event.currentTarget.focus(); onOpen(artifact); }}>
    <span className="shrink-0 text-[10px] font-semibold text-muted">{fileType(artifact)}</span>
    <span className="truncate">{artifactFileName(artifact)}</span>
  </button>;
}
