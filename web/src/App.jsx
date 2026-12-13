import { Plus, RefreshCw, Sparkles } from 'lucide-react';
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api';
import LoginView from './components/LoginView';
import Sidebar, { NAV_ITEMS } from './components/Sidebar';
import { PageSkeleton } from './components/Skeleton';
import { formatDateBR } from './utils/format';
import { clearAllTabCaches } from './utils/tabCache';
import {
  clearVaultKey,
  requestVaultKeyFromTabs,
  setVaultKey,
  startVaultTabSync,
} from './vaultCrypto';
import {
  clearPersistedVaultKey,
  hasPersistedVaultKey,
  restorePersistedVaultKey,
} from './vaultDeviceStore';

const AssetDetailDrawer = lazy(() => import('./components/AssetDetailDrawer'));
const DashboardView = lazy(() => import('./components/DashboardView'));
const ImportSettingsView = lazy(() => import('./components/ImportSettingsView'));
const IncomeView = lazy(() => import('./components/IncomeView'));
const MacroScenarioView = lazy(() => import('./components/MacroScenarioView'));
const PerformanceView = lazy(() => import('./components/PerformanceView'));
const PositionsView = lazy(() => import('./components/PositionsView'));
const RebalanceView = lazy(() => import('./components/RebalanceView'));
const SimulatorView = lazy(() => import('./components/SimulatorView'));
const TransactionModal = lazy(() => import('./components/TransactionModal'));
const TransactionsView = lazy(() => import('./components/TransactionsView'));

const VALID_TAB_IDS = new Set(NAV_ITEMS.map((item) => item.id));

function readTabFromHash() {
  if (typeof window === 'undefined') return 'dashboard';
  const raw = window.location.hash.replace(/^#\/?/, '').trim();
  return VALID_TAB_IDS.has(raw) ? raw : 'dashboard';
}

const AUTO_SYNC_STALE_MS = 30 * 60 * 1000;

function isQuoteSyncStale(lastSyncIso) {
  if (!lastSyncIso) return true;
  const ts = Date.parse(lastSyncIso);
  return Number.isNaN(ts) || Date.now() - ts > AUTO_SYNC_STALE_MS;
}

function DashboardStatusCard({ error, onRetry }) {
  if (error) {
    return (
      <div className="card" style={{ textAlign: 'center', padding: 48 }}>
        <div style={{ color: 'var(--danger)', fontWeight: 600, marginBottom: 8 }}>
          Não foi possível carregar sua carteira
        </div>
        <div className="text-muted" style={{ marginBottom: 16 }}>
          {error}
        </div>
        <button type="button" className="btn btn-primary" onClick={onRetry}>
          Tentar novamente
        </button>
      </div>
    );
  }
  return <PageSkeleton variant="dashboard" />;
}

function getSyncNotice(res) {
  const failedNames = (res.failed || [])
    .map((f) => f.product)
    .filter(Boolean)
    .slice(0, 3)
    .join(', ');
  const suffix = failedNames ? ` (${failedNames})` : '';
  if (res.failed_count > 0 && res.updated_count > 0) {
    return [
      `${res.updated_count} cotações atualizadas, mas ${res.failed_count} falharam${suffix} — mantendo último preço conhecido`,
      'error',
    ];
  }
  if (res.updated_count > 0) {
    return [`${res.updated_count} cotações atualizadas com dados de mercado!`, 'success'];
  }
  if (res.failed_count > 0) {
    return [
      `Não foi possível atualizar ${res.failed_count} cotação(ões)${suffix} — valores mantidos na última operação`,
      'error',
    ];
  }
  return ['Cotações e índices verificados!', 'success'];
}

function TabContent({
  activeTab,
  dashboard,
  hideValues,
  positionFilter,
  refreshKey,
  syncingQuotes,
  lastSyncResult,
  isAdmin,
  onSelectAsset,
  onFilterByClass,
  onNavigate,
  onRefresh,
  onSyncQuotes,
  onOpenTxModal,
  notify,
}) {
  switch (activeTab) {
    case 'dashboard':
      return (
        <DashboardView
          data={dashboard}
          hideValues={hideValues}
          onSelectAsset={onSelectAsset}
          onFilterByClass={onFilterByClass}
          onNavigate={onNavigate}
        />
      );
    case 'performance':
      return <PerformanceView refreshKey={refreshKey} />;
    case 'positions':
      return (
        <PositionsView
          key={`${positionFilter.category}-${positionFilter.subcategory}`}
          positions={dashboard.positions}
          initialCategoryFilter={positionFilter.category}
          initialSubcategoryFilter={positionFilter.subcategory}
          hideValues={hideValues}
          onSelectAsset={onSelectAsset}
          onRefresh={onRefresh}
          notify={notify}
        />
      );
    case 'transactions':
      return (
        <TransactionsView
          hideValues={hideValues}
          onNewTransaction={(suggestions) => onOpenTxModal(null, suggestions)}
          onEditTransaction={(tx, suggestions) => onOpenTxModal(tx, suggestions)}
          onSelectAsset={onSelectAsset}
          onRefresh={onRefresh}
          refreshKey={refreshKey}
          notify={notify}
        />
      );
    case 'rebalance':
      return <RebalanceView hideValues={hideValues} refreshKey={refreshKey} notify={notify} />;
    case 'income':
      return <IncomeView data={dashboard} hideValues={hideValues} onSelectAsset={onSelectAsset} />;
    case 'simulator':
      return <SimulatorView hideValues={hideValues} notify={notify} />;
    case 'macro':
      return (
        <MacroScenarioView
          hideValues={hideValues}
          refreshKey={refreshKey}
          onNavigate={onNavigate}
          notify={notify}
        />
      );
    case 'settings':
      return (
        <ImportSettingsView
          onRefresh={onRefresh}
          onSyncQuotes={onSyncQuotes}
          syncingQuotes={syncingQuotes}
          lastSyncResult={lastSyncResult}
          isAdmin={isAdmin}
          notify={notify}
        />
      );
    default:
      return null;
  }
}

export default function App() {
  const [activeTab, setActiveTab] = useState(readTabFromHash);
  const [dashboard, setDashboard] = useState(null);
  const [dashboardError, setDashboardError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);

  const [theme, setTheme] = useState(() => localStorage.getItem('ww_theme') || 'light');
  const [hideValues, setHideValues] = useState(() => localStorage.getItem('ww_privacy') === '1');

  const [selectedAsset, setSelectedAsset] = useState(null);
  const [positionFilter, setPositionFilter] = useState({ category: 'all', subcategory: 'all' });

  const [txModalState, setTxModalState] = useState({ open: false, tx: null, suggestions: null });
  const [syncingQuotes, setSyncingQuotes] = useState(false);
  const [lastSyncResult, setLastSyncResult] = useState(null);
  const [toast, setToast] = useState(null);
  const [authState, setAuthState] = useState(null);
  const [loginInitialMode, setLoginInitialMode] = useState('login');
  const autoSyncedRef = useRef(false);

  const navigateTab = useCallback((tab) => {
    const target = VALID_TAB_IDS.has(tab) ? tab : 'dashboard';
    setActiveTab(target);
    if (typeof window !== 'undefined' && window.location.hash !== `#${target}`) {
      window.location.hash = target;
    }
  }, []);

  useEffect(() => {
    const onHashChange = () => {
      setActiveTab(readTabFromHash());
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('ww_theme', theme);
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      metaTheme.setAttribute('content', theme === 'dark' ? '#090d16' : '#f4f6fb');
    }
  }, [theme]);

  useEffect(() => {
    localStorage.setItem('ww_privacy', hideValues ? '1' : '0');
  }, [hideValues]);

  const notify = useCallback((message, type = 'success') => {
    setToast({ message, type });
    setTimeout(() => {
      setToast((prev) => (prev?.message === message ? null : prev));
    }, 3600);
  }, []);

  const loadDashboard = useCallback(async () => {
    setDashboardError(null);
    try {
      const data = await api.getDashboard();
      setDashboard(data);
    } catch (err) {
      if (err.status === 401 && err.code === 'vault_locked') {
        setDashboard(null);
        setAuthState((prev) => (prev ? { ...prev, vault_unlocked: false } : prev));
      } else if (err.status === 401) {
        clearVaultKey();
        clearPersistedVaultKey();
        setAuthState((prev) => ({
          authenticated: false,
          is_guest: false,
          is_admin: false,
          vault_unlocked: false,
          google_enabled: prev?.google_enabled || false,
          pending_google: null,
        }));
      } else {
        setDashboardError(err.message || 'Erro inesperado ao carregar sua carteira.');
        notify(`Erro ao carregar dados: ${err.message}`, 'error');
      }
    } finally {
      setLoading(false);
    }
  }, [notify]);

  const checkAuth = useCallback(async () => {
    try {
      await requestVaultKeyFromTabs();
      let status = await api.getAuthMe();
      if (
        status.authenticated &&
        !status.is_guest &&
        !status.vault_unlocked &&
        (await hasPersistedVaultKey(status.user_id))
      ) {
        try {
          const { wrap_secret: wrapSecret } = await api.getVaultWrapSecret();
          const restoredDek = await restorePersistedVaultKey(status.user_id, wrapSecret);
          if (restoredDek) {
            setVaultKey(restoredDek);
            status = await api.getAuthMe();
            if (!status.vault_unlocked) {
              clearVaultKey();
              await clearPersistedVaultKey();
            }
          }
        } catch {
          await clearPersistedVaultKey();
        }
      }
      setAuthState(status);
      if (status.authenticated && (status.is_guest || status.vault_unlocked)) {
        setLoading(true);
        await loadDashboard();
      } else {
        setLoading(false);
      }
    } catch (err) {
      notify(`Erro ao verificar sessão: ${err.message}`, 'error');
      setLoading(false);
    }
  }, [loadDashboard, notify]);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    return startVaultTabSync({
      onRemoteUnlock: () => {
        checkAuth();
      },
      onRemoteLogout: () => {
        clearPersistedVaultKey();
        autoSyncedRef.current = false;
        clearAllTabCaches();
        setDashboard(null);
        setDashboardError(null);
        setSelectedAsset(null);
        setAuthState((prev) => ({
          authenticated: false,
          is_guest: false,
          is_admin: false,
          vault_unlocked: false,
          google_enabled: prev?.google_enabled || false,
          pending_google: null,
        }));
      },
    });
  }, [checkAuth]);

  useEffect(() => {
    const onVaultLocked = () => {
      setDashboard(null);
      setAuthState((prev) => (prev ? { ...prev, vault_unlocked: false } : prev));
    };
    window.addEventListener('ww:vault-locked', onVaultLocked);
    return () => window.removeEventListener('ww:vault-locked', onVaultLocked);
  }, []);

  const handleAuthenticated = useCallback(
    async (session) => {
      autoSyncedRef.current = false;
      clearAllTabCaches();
      setAuthState(session);
      setSelectedAsset(null);
      setLoading(true);
      await loadDashboard();
    },
    [loadDashboard]
  );

  const handleLogout = useCallback(async (nextMode = 'login') => {
    try {
      await api.logout();
    } catch {
      // ignore
    }
    autoSyncedRef.current = false;
    clearAllTabCaches();
    setLoginInitialMode(nextMode);
    setDashboard(null);
    setDashboardError(null);
    setSelectedAsset(null);
    setAuthState((prev) => ({
      authenticated: false,
      is_guest: false,
      is_admin: false,
      vault_unlocked: false,
      google_enabled: prev?.google_enabled || false,
      pending_google: null,
    }));
  }, []);

  const handleRefresh = useCallback(async () => {
    await loadDashboard();
    setRefreshKey((k) => k + 1);
  }, [loadDashboard]);

  useEffect(() => {
    if (!authState?.authenticated || !dashboard || autoSyncedRef.current) return;
    if (!dashboard.positions?.length) return;
    if (!isQuoteSyncStale(dashboard.settings?.last_quote_sync)) {
      autoSyncedRef.current = true;
      return;
    }
    autoSyncedRef.current = true;
    let cancelled = false;
    setSyncingQuotes(true);
    api
      .syncMarketPrices()
      .then((res) => {
        if (cancelled) return;
        setLastSyncResult(res);
        if (res.updated_count > 0 || Object.keys(res.benchmarks || {}).length > 0) {
          handleRefresh();
        }
      })
      .catch(() => {
        // Silent background sync: keep fallback/cached prices if offline
      })
      .finally(() => {
        if (!cancelled) setSyncingQuotes(false);
      });
    return () => {
      cancelled = true;
    };
  }, [authState?.authenticated, dashboard, handleRefresh]);

  const handleSyncQuotes = async () => {
    setSyncingQuotes(true);
    try {
      const res = await api.syncMarketPrices();
      setLastSyncResult(res);
      await handleRefresh();
      const [message, kind] = getSyncNotice(res);
      notify(message, kind);
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSyncingQuotes(false);
    }
  };

  const handleSaveTransaction = async (payload, txId) => {
    try {
      if (txId) {
        await api.updateTransaction(txId, payload);
        notify('Lançamento atualizado com sucesso', 'success');
      } else {
        await api.createTransaction(payload);
        notify('Lançamento adicionado à carteira!', 'success');
      }
      await handleRefresh();
    } catch (err) {
      notify(err.message, 'error');
      throw err;
    }
  };

  const handleFilterByClass = (filter) => {
    if (typeof filter === 'string') {
      setPositionFilter({ category: filter, subcategory: 'all' });
    } else {
      setPositionFilter({
        category: filter?.category || 'all',
        subcategory: filter?.subcategory || 'all',
      });
    }
    navigateTab('positions');
  };

  const currentNav = NAV_ITEMS.find((n) => n.id === activeTab) || NAV_ITEMS[0];
  const defaultSuggestions = {
    products: (dashboard?.positions || []).map((p) => p.product),
    institutions: (dashboard?.allocation_by_institution || []).map((i) => i.name),
  };

  if (authState === null) {
    return (
      <div className="login-shell">
        <div className="text-muted">Carregando...</div>
      </div>
    );
  }

  if (!authState.authenticated) {
    return (
      <LoginView
        initialMode={loginInitialMode}
        googleEnabled={authState.google_enabled}
        pendingGoogle={authState.pending_google}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  if (!authState.is_guest && !authState.vault_unlocked) {
    return (
      <LoginView
        lockedSession={authState}
        onAuthenticated={handleAuthenticated}
        onLogout={() => handleLogout('login')}
      />
    );
  }

  return (
    <div className="app-shell">
      <Sidebar
        activeTab={activeTab}
        onSelectTab={(tab) => {
          if (tab !== 'positions') setPositionFilter({ category: 'all', subcategory: 'all' });
          navigateTab(tab);
        }}
        summary={dashboard?.summary}
        privacy={hideValues}
        onTogglePrivacy={() => setHideValues((v) => !v)}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
        session={authState}
        onLogout={() => handleLogout('login')}
      />

      <main className="main-area">
        {authState.is_guest && (
          <div className="guest-banner">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Sparkles size={15} color="var(--accent)" />
              <span>
                <strong>Modo Convidado</strong> — carteira demonstração em memória (alterações não
                são salvas).
              </span>
            </div>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => handleLogout('register')}
            >
              Criar conta
            </button>
          </div>
        )}

        <header className="topbar">
          <div className="topbar-title-group">
            <h1>{currentNav.label}</h1>
            <div className="topbar-subtitle">
              {dashboard
                ? `Posição consolidada em ${formatDateBR(dashboard.as_of)} · CDI ${dashboard.settings?.cdi_annual || '14.15'}% a.a.`
                : 'Carregando carteira...'}
            </div>
          </div>

          <div className="topbar-actions">
            <button
              type="button"
              className="btn"
              disabled={syncingQuotes}
              onClick={handleSyncQuotes}
            >
              <RefreshCw size={15} className={syncingQuotes ? 'spin' : ''} />
              <span>{syncingQuotes ? 'Atualizando...' : 'Atualizar Cotações'}</span>
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() =>
                setTxModalState({ open: true, tx: null, suggestions: defaultSuggestions })
              }
            >
              <Plus size={16} />
              <span>Novo Lançamento</span>
            </button>
          </div>
        </header>

        <div className="content-container">
          {loading || !dashboard ? (
            <DashboardStatusCard
              error={dashboardError}
              onRetry={() => {
                setLoading(true);
                loadDashboard();
              }}
            />
          ) : (
            <Suspense
              fallback={
                <PageSkeleton
                  variant={
                    activeTab === 'macro'
                      ? 'macro'
                      : activeTab === 'transactions'
                        ? 'table'
                        : 'dashboard'
                  }
                />
              }
            >
              <TabContent
                activeTab={activeTab}
                dashboard={dashboard}
                hideValues={hideValues}
                positionFilter={positionFilter}
                refreshKey={refreshKey}
                syncingQuotes={syncingQuotes}
                lastSyncResult={lastSyncResult}
                isAdmin={Boolean(authState?.is_admin)}
                onSelectAsset={setSelectedAsset}
                onFilterByClass={handleFilterByClass}
                onNavigate={navigateTab}
                onRefresh={handleRefresh}
                onSyncQuotes={handleSyncQuotes}
                onOpenTxModal={(tx, suggestions) =>
                  setTxModalState({ open: true, tx, suggestions })
                }
                notify={notify}
              />
            </Suspense>
          )}
        </div>
      </main>

      {selectedAsset && (
        <Suspense fallback={null}>
          <AssetDetailDrawer
            product={selectedAsset}
            hideValues={hideValues}
            onClose={() => setSelectedAsset(null)}
            onRenamed={(newProduct) => {
              setSelectedAsset(newProduct);
              handleRefresh();
            }}
            notify={notify}
          />
        </Suspense>
      )}

      {txModalState.open && (
        <Suspense fallback={null}>
          <TransactionModal
            initialTx={txModalState.tx}
            suggestions={txModalState.suggestions || defaultSuggestions}
            onClose={() => setTxModalState({ open: false, tx: null, suggestions: null })}
            onSave={handleSaveTransaction}
            onRefresh={handleRefresh}
            notify={notify}
          />
        </Suspense>
      )}

      {toast && (
        <div className={`toast ${toast.type === 'error' ? 'error' : ''}`}>
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
}
