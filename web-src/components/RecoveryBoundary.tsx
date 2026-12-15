import {Component, type ReactNode} from 'react';
import i18n from '../i18n';

// No exception text or response data in the fallback. Retry is explicit so a
// faulty render never creates a remount loop or replays a user action.
export class RecoveryBoundary extends Component<{
  children: ReactNode;
  refresh?: () => Promise<void>;
}> {
  state = {failed: false};
  static getDerivedStateFromError() { return {failed: true}; }

  render() {
    if (!this.state.failed) return this.props.children;
    const {refresh} = this.props;
    return <section role="alert" data-testid={refresh ? 'pane-error' : 'shell-error'}
      className="min-w-0 overflow-auto bg-surface p-4 text-sm text-ink">
      <p>{i18n.t(refresh ? 'recovery.pane' : 'recovery.shell')}</p>
      <button type="button" className="mt-2 rounded-lg border border-line px-3 py-2"
        onClick={async () => {
          if (!refresh) { window.location.reload(); return; }
          await refresh();
          this.setState({failed: false});
        }}>{i18n.t(refresh ? 'recovery.retry' : 'recovery.reload')}</button>
    </section>;
  }
}
