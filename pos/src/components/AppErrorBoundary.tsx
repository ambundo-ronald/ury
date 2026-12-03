import { Component, type ErrorInfo, type ReactNode } from 'react';

interface State {
  error: Error | null;
}

/**
 * A crash anywhere in the POS used to leave a blank white screen. Show what
 * broke and a way out instead. Plain English: the translations may be what
 * failed to load.
 */
export default class AppErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('POS crashed', error, info.componentStack);
  }

  private clearAndReload = () => {
    // Saved order tabs from an older version are the usual suspect; the
    // orders themselves are on the server.
    try {
      localStorage.removeItem('posOrderTabsData');
      sessionStorage.clear();
    } catch {
      /* storage blocked: reload anyway */
    }
    window.location.reload();
  };

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16, background: '#f9fafb', fontFamily: 'system-ui, sans-serif' }}>
        <div style={{ maxWidth: 480, width: '100%', background: '#fff', border: '1px solid #e5e7eb', borderRadius: 12, padding: 24 }}>
          <h1 style={{ fontSize: 18, fontWeight: 600, margin: '0 0 8px', color: '#111827' }}>The POS hit a problem</h1>
          <p style={{ fontSize: 14, color: '#4b5563', margin: '0 0 12px' }}>
            Your orders are safe on the server. Reload to carry on. If this keeps happening, use “Clear and reload”.
          </p>
          <pre style={{ fontSize: 12, color: '#b91c1c', background: '#fef2f2', padding: 8, borderRadius: 6, whiteSpace: 'pre-wrap', wordBreak: 'break-word', margin: '0 0 16px' }}>
            {error.message || String(error)}
          </pre>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" onClick={() => window.location.reload()} style={{ flex: 1, padding: '10px 12px', borderRadius: 8, border: 'none', background: '#2563eb', color: '#fff', fontWeight: 600, cursor: 'pointer' }}>
              Reload
            </button>
            <button type="button" onClick={this.clearAndReload} style={{ flex: 1, padding: '10px 12px', borderRadius: 8, border: '1px solid #d1d5db', background: '#fff', color: '#111827', fontWeight: 600, cursor: 'pointer' }}>
              Clear and reload
            </button>
          </div>
        </div>
      </div>
    );
  }
}
