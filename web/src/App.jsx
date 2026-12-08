import { Lock, Plus, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { api, setStoredApiToken } from './api';
import AssetDetailDrawer from './components/AssetDetailDrawer';
import DashboardView from './components/DashboardView';
import ImportSettingsView from './components/ImportSettingsView';
import IncomeView from './components/IncomeView';
import PerformanceView from './components/PerformanceView';
import PositionsView from './components/PositionsView';
import RebalanceView from './components/RebalanceView';
import Sidebar, { NAV_ITEMS } from './components/Sidebar';
import TransactionModal from './components/TransactionModal';
import TransactionsView from './components/TransactionsView';
import { formatDateBR } from './utils/format';

export default function App() {
  const [activeTab, setActiveTab] = useState('dashboard');
  const [dashboard, setDashboard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);

  const [theme, setTheme] = useState(() => localStorage.getItem('ww_theme') || 'dark');
  const [hideValues, setHideValues] = useState(false);

  const [selectedAsset, setSelectedAsset] = useState(null);
  const [positionFilter, setPositionFilter] = useState({ category: 'all', subcategory: 'all' });

  const [txModalState, setTxModalState] = useState({ open: false, tx: null, suggestions: null });
  const [syncingQuotes, setSyncingQuotes] = useState(false);
  const [lastSyncResult, setLastSyncResult] = useState(null);
  const [toast, setToast] = useState(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [apiTokenInput, setApiTokenInput] = useState('');

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('ww_theme', theme);
  }, [theme]);

  const notify = useCallback((message, type = 'success') => {
    setToast({ message, type });
    setTimeout(() => {
      setToast((prev) => (prev?.message === message ? null : prev));
    }, 3600);
  }, []);

  const loadDashboard = useCallback(async () => {
    try {
      const data = await api.getDashboard();
      setAuthRequired(false);
      setDashboard(data);
    } catch (err) {
      if (err.status === 401) {
        setAuthRequired(true);
      } else {
        notify(`Erro ao carregar dados: ${err.message}`, 'error');
      }
    } finally {
      setLoading(false);
    }
  }, [notify]);

  const handleTokenSubmit = async (e) => {
    e.preventDefault();
    setStoredApiToken(apiTokenInput);
    setApiTokenInput('');
    setLoading(true);
    await loadDashboard();
  };

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  const handleRefresh = useCallback(async () => {
    await loadDashboard();
    setRefreshKey((k) => k + 1);
  }, [loadDashboard]);

  const handleSyncQuotes = async () => {
    setSyncingQuotes(true);
    try {
      const res = await api.syncMarketPrices();
      setLastSyncResult(res);
      await handleRefresh();
      if (res.updated_count > 0) {
        notify(`${res.updated_count} cotações atualizadas com dados de mercado!`, 'success');
      } else {
        notify('Sem conexão com provedores de cotação — valores mantidos em fallback', 'error');
      }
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
    setActiveTab('positions');
  };

  const currentNav = NAV_ITEMS.find((n) => n.id === activeTab) || NAV_ITEMS[0];
  const defaultSuggestions = {
    products: (dashboard?.positions || []).map((p) => p.product),
    institutions: (dashboard?.allocation_by_institution || []).map((i) => i.name),
  };

  return (
    <div className="app-shell">
      <Sidebar
        activeTab={activeTab}
        onSelectTab={(tab) => {
          if (tab !== 'positions') setPositionFilter({ category: 'all', subcategory: 'all' });
          setActiveTab(tab);
        }}
        summary={dashboard?.summary}
        privacy={hideValues}
        onTogglePrivacy={() => setHideValues((v) => !v)}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
      />

      <main className="main-area">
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
            <div
              className="card"
              style={{ textAlign: 'center', padding: 64, color: 'var(--text-muted)' }}
            >
              Carregando sua carteira...
            </div>
          ) : (
            <>
              {activeTab === 'dashboard' && (
                <DashboardView
                  data={dashboard}
                  hideValues={hideValues}
                  onSelectAsset={setSelectedAsset}
                  onFilterByClass={handleFilterByClass}
                  onNavigate={setActiveTab}
                />
              )}

              {activeTab === 'performance' && <PerformanceView refreshKey={refreshKey} />}

              {activeTab === 'positions' && (
                <PositionsView
                  key={`${positionFilter.category}-${positionFilter.subcategory}`}
                  positions={dashboard.positions}
                  initialCategoryFilter={positionFilter.category}
                  initialSubcategoryFilter={positionFilter.subcategory}
                  hideValues={hideValues}
                  onSelectAsset={setSelectedAsset}
                  onRefresh={handleRefresh}
                  notify={notify}
                />
              )}

              {activeTab === 'transactions' && (
                <TransactionsView
                  hideValues={hideValues}
                  onNewTransaction={(suggestions) =>
                    setTxModalState({ open: true, tx: null, suggestions })
                  }
                  onEditTransaction={(tx, suggestions) =>
                    setTxModalState({ open: true, tx, suggestions })
                  }
                  onSelectAsset={setSelectedAsset}
                  onRefresh={handleRefresh}
                  refreshKey={refreshKey}
                  notify={notify}
                />
              )}

              {activeTab === 'rebalance' && (
                <RebalanceView hideValues={hideValues} refreshKey={refreshKey} notify={notify} />
              )}

              {activeTab === 'income' && (
                <IncomeView
                  data={dashboard}
                  hideValues={hideValues}
                  onSelectAsset={setSelectedAsset}
                />
              )}

              {activeTab === 'settings' && (
                <ImportSettingsView
                  onRefresh={handleRefresh}
                  onSyncQuotes={handleSyncQuotes}
                  syncingQuotes={syncingQuotes}
                  lastSyncResult={lastSyncResult}
                  notify={notify}
                />
              )}
            </>
          )}
        </div>
      </main>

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

      {txModalState.open && (
        <TransactionModal
          initialTx={txModalState.tx}
          suggestions={txModalState.suggestions || defaultSuggestions}
          onClose={() => setTxModalState({ open: false, tx: null, suggestions: null })}
          onSave={handleSaveTransaction}
          onRefresh={handleRefresh}
          notify={notify}
        />
      )}

      {authRequired && (
        <div className="overlay center">
          <div className="modal" style={{ maxWidth: 420 }}>
            <div className="modal-header">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Lock size={18} />
                <h2 style={{ fontSize: '1.05rem', fontWeight: 800 }}>Autenticação Necessária</h2>
              </div>
            </div>
            <form onSubmit={handleTokenSubmit}>
              <div className="modal-body">
                <div className="form-field">
                  <label htmlFor="api-token-input">Token de Acesso da API</label>
                  <input
                    id="api-token-input"
                    type="password"
                    className="input mono"
                    required
                    autoComplete="current-password"
                    placeholder="Informe o token WEALTH_WATCHER_API_TOKEN"
                    value={apiTokenInput}
                    onChange={(e) => setApiTokenInput(e.target.value)}
                  />
                </div>
              </div>
              <div className="modal-footer">
                <button type="submit" className="btn btn-primary">
                  Entrar
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {toast && (
        <div className={`toast ${toast.type === 'error' ? 'error' : ''}`}>
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
}
