import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Bot,
  Check,
  ChefHat,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Send,
  Trash2,
  User,
  UtensilsCrossed,
  X,
} from 'lucide-react';
import './App.css';
import {
  createSession,
  deleteSession,
  getHealth,
  getMenu,
  listSessions,
  resetMenu,
  sendMessage,
} from './api';
import type { HealthResponse, MenuResponse, Session } from './types';

const QUICK_PROMPTS = [
  'Show me the menu',
  '2 dosa and 1 idli',
  '1 biryani',
  'Cancel order',
];

function formatTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return '';
  }
}

function stockBadgeClass(stock: number): 'ok' | 'low' | 'out' {
  if (stock <= 0) return 'out';
  if (stock <= 2) return 'low';
  return 'ok';
}

function stockLabel(stock: number): string {
  if (stock <= 0) return 'Sold Out';
  if (stock <= 2) return `Low (${stock} left)`;
  return `${stock} in stock`;
}

function statusBadgeMeta(session: Session): {
  label: string;
  className: string;
} {
  if (session.status === 'awaiting_confirmation') {
    return { label: 'Confirm Order', className: 'awaiting_confirmation' };
  }
  if (session.status === 'awaiting_input') {
    return { label: 'Taking Order', className: 'awaiting_input' };
  }
  if (session.outcome === 'served') {
    return { label: 'Served', className: 'served' };
  }
  if (session.outcome === 'human_staff') {
    return { label: 'Staff Assisting', className: 'human_staff' };
  }
  return { label: 'Closed', className: 'cancelled' };
}

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [backendOnline, setBackendOnline] = useState<boolean>(false);
  const [menu, setMenu] = useState<MenuResponse | null>(null);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [input, setInput] = useState<string>('');
  const [loadingInit, setLoadingInit] = useState<boolean>(true);
  const [sending, setSending] = useState<boolean>(false);
  const [resettingMenu, setResettingMenu] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);

  const activeSession = sessions.find((s) => s.session_id === activeId) ?? null;

  const loadWorkspace = useCallback(async (showSpinner = true) => {
    if (showSpinner) {
      setLoadingInit(true);
    }
    setError(null);
    try {
      const [healthData, menuData, existingSessions] = await Promise.all([
        getHealth(),
        getMenu(),
        listSessions(),
      ]);
      setHealth(healthData);
      setBackendOnline(true);
      setMenu(menuData);

      if (existingSessions.length > 0) {
        setSessions(existingSessions);
        setActiveId(existingSessions[0].session_id);
      } else {
        const created = await createSession('Table 1');
        setSessions([created]);
        setActiveId(created.session_id);
      }
    } catch (err) {
      setBackendOnline(false);
      setError(
        err instanceof Error
          ? err.message
          : 'Unable to reach DineMate FastAPI server.',
      );
    } finally {
      setLoadingInit(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      try {
        const [healthData, menuData, existingSessions] = await Promise.all([
          getHealth(),
          getMenu(),
          listSessions(),
        ]);
        if (cancelled) return;
        setHealth(healthData);
        setBackendOnline(true);
        setMenu(menuData);

        if (existingSessions.length > 0) {
          setSessions(existingSessions);
          setActiveId(existingSessions[0].session_id);
        } else {
          const created = await createSession('Table 1');
          if (cancelled) return;
          setSessions([created]);
          setActiveId(created.session_id);
        }
      } catch (err) {
        if (cancelled) return;
        setBackendOnline(false);
        setError(
          err instanceof Error
            ? err.message
            : 'Unable to reach DineMate FastAPI server.',
        );
      } finally {
        if (!cancelled) {
          setLoadingInit(false);
        }
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [activeSession?.messages.length]);

  useEffect(() => {
    timelineEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [activeSession?.events.length]);

  const upsertSession = useCallback((updated: Session) => {
    setSessions((prev) => {
      const exists = prev.some((s) => s.session_id === updated.session_id);
      if (!exists) return [updated, ...prev];
      return prev.map((s) =>
        s.session_id === updated.session_id ? updated : s,
      );
    });
  }, []);

  const handleNewSession = async () => {
    setError(null);
    try {
      const created = await createSession();
      setSessions((prev) => [created, ...prev]);
      setActiveId(created.session_id);
      setInput('');
      const healthData = await getHealth();
      setHealth(healthData);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start session');
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    setError(null);
    try {
      await deleteSession(sessionId);
      const remaining = sessions.filter((s) => s.session_id !== sessionId);
      if (remaining.length > 0) {
        setSessions(remaining);
        if (activeId === sessionId) {
          setActiveId(remaining[0].session_id);
        }
      } else {
        const created = await createSession('Table 1');
        setSessions([created]);
        setActiveId(created.session_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to close session');
    }
  };

  const submitText = async (rawText: string) => {
    const trimmed = rawText.trim();
    if (!trimmed || !activeSession || sending) return;
    if (activeSession.status === 'completed') return;

    setSending(true);
    setError(null);
    try {
      const result = await sendMessage(activeSession.session_id, trimmed);
      upsertSession(result.session);
      setMenu(result.menu);
      setInput('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send message');
    } finally {
      setSending(false);
    }
  };

  const handleResetMenu = async () => {
    setResettingMenu(true);
    setError(null);
    try {
      const fresh = await resetMenu();
      setMenu(fresh);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reset menu');
    } finally {
      setResettingMenu(false);
    }
  };

  const handlePrefillDish = (dish: string) => {
    if (!activeSession || activeSession.status !== 'awaiting_input') return;
    setInput((prev) => (prev.trim() ? `${prev.trim()} and 1 ${dish}` : `1 ${dish}`));
  };

  const badge = activeSession ? statusBadgeMeta(activeSession) : null;
  const maxStock = Math.max(
    10,
    ...(menu?.items.map((item) => item.stock) ?? [10]),
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-icon" aria-hidden="true">
            <UtensilsCrossed size={21} />
          </div>
          <div>
            <h1 className="brand-title">DineMate</h1>
            <p className="brand-subtitle">
              LangGraph + Groq Restaurant Ordering Assistant
            </p>
          </div>
        </div>

        <div className="topbar-controls">
          <div
            className={`health-pill ${backendOnline ? 'online' : 'offline'}`}
            title={health ? `Model: ${health.model}` : 'Backend connection'}
          >
            <span className="dot" />
            <span>{backendOnline ? 'FastAPI Connected' : 'Disconnected'}</span>
            {health?.model ? (
              <span className="model-tag">• {health.model}</span>
            ) : null}
          </div>

          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => void loadWorkspace()}
            disabled={loadingInit}
          >
            <RefreshCw size={15} className={loadingInit ? 'spin' : ''} />
            Refresh
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleNewSession()}
            disabled={!backendOnline}
          >
            <Plus size={15} />
            New Table
          </button>
        </div>
      </header>

      <nav className="sessions-bar" aria-label="Active table sessions">
        {sessions.map((sess) => (
          <button
            key={sess.session_id}
            type="button"
            className={`session-tab ${
              sess.session_id === activeId ? 'active' : ''
            }`}
            onClick={() => setActiveId(sess.session_id)}
          >
            <span className={`tab-dot ${sess.status}`} />
            <span>{sess.table_label}</span>
          </button>
        ))}
      </nav>

      <main className="workspace">
        {/* Left/Center: Conversation Panel */}
        <section className="card chat-panel" aria-label="Order conversation">
          <div className="chat-header">
            <div className="chat-header-left">
              <ChefHat size={18} color="#c84b31" />
              <h2 className="chat-header-title">
                {activeSession ? activeSession.table_label : 'Loading session...'}
              </h2>
              {badge ? (
                <span className={`status-badge ${badge.className}`}>
                  {badge.label}
                </span>
              ) : null}
            </div>

            {activeSession ? (
              <button
                type="button"
                className="btn btn-ghost btn-icon"
                title="Close table session"
                onClick={() => void handleDeleteSession(activeSession.session_id)}
              >
                <Trash2 size={15} />
              </button>
            ) : null}
          </div>

          <div className="messages-scroll">
            {loadingInit ? (
              <div className="msg-row assistant">
                <div className="avatar assistant">
                  <Loader2 size={16} className="spin" />
                </div>
                <div className="bubble">Connecting to DineMate kitchen...</div>
              </div>
            ) : (
              activeSession?.messages.map((msg) => {
                const outcomeClass =
                  msg.kind === 'outcome' && msg.meta?.outcome
                    ? `outcome-${msg.meta.outcome}`
                    : '';
                const kindClass = msg.kind === 'confirm' ? 'confirm' : '';
                const itemEntries = msg.meta?.items
                  ? Object.entries(msg.meta.items)
                  : [];

                return (
                  <div
                    key={msg.id}
                    className={`msg-row ${msg.role} ${kindClass} ${outcomeClass}`}
                  >
                    <div className={`avatar ${msg.role}`}>
                      {msg.role === 'user' ? (
                        <User size={15} />
                      ) : (
                        <Bot size={15} />
                      )}
                    </div>
                    <div>
                      <div className="bubble">
                        <div>{msg.content}</div>
                        {itemEntries.length > 0 ? (
                          <div className="order-chips">
                            {itemEntries.map(([dish, qty]) => (
                              <span key={dish} className="order-chip">
                                {qty}× {dish}
                              </span>
                            ))}
                          </div>
                        ) : null}
                      </div>
                      <div className="msg-meta">{formatTime(msg.timestamp)}</div>
                    </div>
                  </div>
                );
              })
            )}

            {sending ? (
              <div className="msg-row assistant">
                <div className="avatar assistant">
                  <Loader2 size={15} className="spin" />
                </div>
                <div className="bubble">Checking with kitchen...</div>
              </div>
            ) : null}
            <div ref={messagesEndRef} />
          </div>

          {error ? (
            <div className="error-banner" role="alert">
              <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <AlertTriangle size={15} />
                {error}
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-icon"
                onClick={() => setError(null)}
                aria-label="Dismiss error"
              >
                <X size={14} />
              </button>
            </div>
          ) : null}

          {activeSession?.status === 'awaiting_confirmation' ? (
            <div className="confirm-bar">
              <span className="confirm-bar-text">
                Confirm reserving stock &amp; sending this order to the kitchen?
              </span>
              <div className="confirm-actions">
                <button
                  type="button"
                  className="btn btn-sage"
                  disabled={sending}
                  onClick={() => void submitText('yes')}
                >
                  <Check size={15} />
                  Confirm (Yes)
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  disabled={sending}
                  onClick={() => void submitText('no')}
                >
                  <X size={15} />
                  Change Order (No)
                </button>
              </div>
            </div>
          ) : null}

          {activeSession?.status === 'awaiting_input' ? (
            <div className="suggestions-bar">
              {QUICK_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="suggestion-chip"
                  disabled={sending}
                  onClick={() => void submitText(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>
          ) : null}

          {activeSession?.status === 'completed' ? (
            <div className="completed-footer">
              <span className="completed-note">
                This table session has finished. Start a fresh table to place
                another order.
              </span>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleNewSession()}
              >
                <Plus size={15} />
                Start New Order
              </button>
            </div>
          ) : (
            <form
              className="composer"
              onSubmit={(e) => {
                e.preventDefault();
                void submitText(input);
              }}
            >
              <input
                type="text"
                className="composer-input"
                placeholder={
                  activeSession?.status === 'awaiting_confirmation'
                    ? 'Reply "yes" to confirm or "no" to change...'
                    : 'Type your order (e.g. "2 dosa and 1 idli")...'
                }
                value={input}
                onChange={(e) => setInput(e.target.value)}
                disabled={!activeSession || sending || !backendOnline}
              />
              <button
                type="submit"
                className="btn btn-primary"
                disabled={
                  !activeSession || sending || !input.trim() || !backendOnline
                }
              >
                {sending ? (
                  <Loader2 size={16} className="spin" />
                ) : (
                  <Send size={16} />
                )}
                Send
              </button>
            </form>
          )}
        </section>

        {/* Right Sidebar: Menu Stock + State + Pipeline Trace */}
        <aside className="sidebar">
          <div className="card side-card">
            <div className="side-card-header">
              <h3 className="side-card-title">
                <UtensilsCrossed size={16} color="#c84b31" />
                Live Kitchen Menu
              </h3>
              <button
                type="button"
                className="btn btn-ghost"
                style={{ padding: '5px 10px', fontSize: '0.77rem' }}
                onClick={() => void handleResetMenu()}
                disabled={resettingMenu || !backendOnline}
                title="Restore default stock: dosa 10, idli 5, biryani 2"
              >
                <RotateCcw
                  size={13}
                  className={resettingMenu ? 'spin' : ''}
                />
                Reset Stock
              </button>
            </div>

            <div className="menu-list">
              {menu?.items.map((item) => {
                const statusClass = stockBadgeClass(item.stock);
                const pct = Math.min(
                  100,
                  Math.round((item.stock / maxStock) * 100),
                );
                return (
                  <div key={item.name} className="menu-row">
                    <div className="menu-row-top">
                      <span className="dish-name">{item.name}</span>
                      <span className={`stock-badge ${statusClass}`}>
                        {stockLabel(item.stock)}
                      </span>
                    </div>
                    <div className="stock-bar-track">
                      <div
                        className={`stock-bar-fill ${statusClass}`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <div className="menu-row-actions">
                      <span>SQLite inventory</span>
                      <button
                        type="button"
                        className="quick-add-btn"
                        disabled={
                          item.stock <= 0 ||
                          activeSession?.status !== 'awaiting_input'
                        }
                        onClick={() => handlePrefillDish(item.name)}
                      >
                        + Add 1 {item.name}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="card side-card">
            <div className="side-card-header">
              <h3 className="side-card-title">
                <Activity size={16} color="#c84b31" />
                Order State &amp; Limits
              </h3>
            </div>

            <div className="metrics-grid">
              <div className="metric-box">
                <div className="metric-label">Order Attempts</div>
                <div className="metric-value">
                  {activeSession?.order_attempts ?? 0} / 3
                </div>
              </div>
              <div className="metric-box">
                <div className="metric-label">Cook Retries</div>
                <div className="metric-value">
                  {activeSession?.cook_retries ?? 0} / 2
                </div>
              </div>
            </div>

            <div style={{ fontSize: '0.82rem', color: 'var(--ink-muted)' }}>
              <strong>Parsed Basket:</strong>{' '}
              {activeSession && Object.keys(activeSession.items).length > 0 ? (
                <div className="order-chips" style={{ marginTop: 6 }}>
                  {Object.entries(activeSession.items).map(([dish, qty]) => (
                    <span key={dish} className="order-chip">
                      {qty}× {dish}
                    </span>
                  ))}
                </div>
              ) : (
                <span>No active items yet</span>
              )}
            </div>
          </div>

          <div className="card side-card">
            <div className="side-card-header">
              <h3 className="side-card-title">
                <ChefHat size={16} color="#c84b31" />
                Agent Graph Timeline
              </h3>
            </div>

            <div className="timeline">
              {activeSession?.events.map((ev) => (
                <div key={ev.id} className="timeline-item">
                  <span className={`timeline-dot ${ev.status}`} />
                  <div>
                    <div className="timeline-title">
                      <span>{ev.label}</span>
                      <span className="node-tag">{ev.node}</span>
                    </div>
                    <div className="timeline-detail">{ev.detail}</div>
                  </div>
                </div>
              ))}
              <div ref={timelineEndRef} />
            </div>
          </div>
        </aside>
      </main>
    </div>
  );
}
