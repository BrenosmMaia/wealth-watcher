import {
  ArrowLeftRight,
  Briefcase,
  Coins,
  Eye,
  EyeOff,
  FlaskConical,
  Globe,
  LayoutDashboard,
  LineChart,
  LogOut,
  Moon,
  MoreHorizontal,
  Scale,
  Settings,
  Sun,
  X,
} from 'lucide-react';
import { useState } from 'react';
import { formatBRL, formatPct } from '../utils/format.js';

export const NAV_ITEMS = [
  { id: 'dashboard', label: 'Visão Geral', short: 'Início', icon: LayoutDashboard },
  { id: 'performance', label: 'Rentabilidade', short: 'Rentab.', icon: LineChart },
  { id: 'positions', label: 'Minha Carteira', short: 'Carteira', icon: Briefcase },
  { id: 'transactions', label: 'Lançamentos', short: 'Extrato', icon: ArrowLeftRight },
  { id: 'rebalance', label: 'Rebalanceamento', short: 'Metas', icon: Scale },
  { id: 'income', label: 'Proventos & Vendas', short: 'Proventos', icon: Coins },
  { id: 'simulator', label: 'Simulador', short: 'Simulador', icon: FlaskConical },
  { id: 'macro', label: 'Cenário Macro', short: 'Macro', icon: Globe },
  { id: 'settings', label: 'Importar & Ajustes', short: 'Ajustes', icon: Settings },
];

const MOBILE_PRIMARY_IDS = new Set(['dashboard', 'performance', 'positions', 'transactions']);

export default function Sidebar({
  activeTab,
  onSelectTab,
  summary,
  privacy,
  onTogglePrivacy,
  theme,
  onToggleTheme,
  session,
  onLogout,
}) {
  const [moreOpen, setMoreOpen] = useState(false);
  const isPositive = (summary?.total_return_pct || 0) >= 0;
  const mobilePrimary = NAV_ITEMS.filter((item) => MOBILE_PRIMARY_IDS.has(item.id));
  const mobileSecondary = NAV_ITEMS.filter((item) => !MOBILE_PRIMARY_IDS.has(item.id));
  const isSecondaryActive = mobileSecondary.some((item) => item.id === activeTab);

  const handleMobileSelect = (id) => {
    setMoreOpen(false);
    onSelectTab(id);
  };

  return (
    <>
      <aside className="sidebar">
        <div className="brand">
          <img
            src="/logo.svg"
            alt="Wealth Watcher"
            width={38}
            height={38}
            style={{ borderRadius: 10, flexShrink: 0 }}
          />
          <div>
            <div className="brand-title">Wealth Watcher</div>
            <div className="brand-sub">Carteira Inteligente</div>
          </div>
        </div>

        <nav className="nav-list">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                className={`nav-item ${activeTab === item.id ? 'active' : ''}`}
                onClick={() => onSelectTab(item.id)}
              >
                <Icon size={18} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          {summary && (
            <div className="sidebar-mini-card">
              <div className="sidebar-mini-label">Patrimônio Atual</div>
              <div className="sidebar-mini-val mono">
                {formatBRL(summary.total_equity, privacy)}
              </div>
              <div style={{ marginTop: 6, display: 'flex', alignItems: 'center', gap: 6 }}>
                <span className={`pill ${isPositive ? 'pill-pos' : 'pill-neg'}`}>
                  {formatPct(summary.total_return_pct, true)}
                </span>
                <span className="text-muted" style={{ fontSize: '0.73rem' }}>
                  {summary.open_assets_count} ativos
                </span>
              </div>
            </div>
          )}

          <div className="sidebar-actions-row">
            <button
              type="button"
              className="btn btn-sm"
              onClick={onTogglePrivacy}
              title="Ocultar ou exibir valores monetários"
            >
              {privacy ? <EyeOff size={15} /> : <Eye size={15} />}
              <span>{privacy ? 'Oculto' : 'Valores'}</span>
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={onToggleTheme}
              title="Alternar tema claro/escuro"
            >
              {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
              <span>{theme === 'dark' ? 'Claro' : 'Escuro'}</span>
            </button>
          </div>

          {session && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                paddingTop: 8,
                borderTop: '1px solid var(--border-subtle)',
                fontSize: 12,
              }}
            >
              <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                <div style={{ fontWeight: 600 }}>
                  {session.is_guest ? 'Convidado' : session.name || session.email}
                </div>
                {!session.is_guest && (
                  <div className="text-muted" style={{ fontSize: 11 }}>
                    {session.email}
                  </div>
                )}
              </div>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={onLogout}
                title="Sair da conta"
              >
                <LogOut size={14} />
              </button>
            </div>
          )}
        </div>
      </aside>

      {moreOpen && (
        <div className="mobile-more-backdrop">
          <button
            type="button"
            className="mobile-more-dismiss"
            aria-label="Fechar menu"
            onClick={() => setMoreOpen(false)}
          />
          <div
            className="mobile-more-sheet"
            role="dialog"
            aria-modal="true"
            aria-label="Mais opções"
          >
            <div className="mobile-more-header">
              <span style={{ fontWeight: 700, fontSize: '0.92rem' }}>Navegação & Opções</span>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setMoreOpen(false)}
                aria-label="Fechar menu"
              >
                <X size={16} />
              </button>
            </div>

            <div className="mobile-more-grid">
              {mobileSecondary.map((item) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`mobile-more-item ${activeTab === item.id ? 'active' : ''}`}
                    onClick={() => handleMobileSelect(item.id)}
                  >
                    <Icon size={18} />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>

            <div className="mobile-more-actions">
              <button type="button" className="btn btn-sm" onClick={onTogglePrivacy}>
                {privacy ? <EyeOff size={15} /> : <Eye size={15} />}
                <span>{privacy ? 'Oculto' : 'Valores'}</span>
              </button>
              <button type="button" className="btn btn-sm" onClick={onToggleTheme}>
                {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
                <span>{theme === 'dark' ? 'Claro' : 'Escuro'}</span>
              </button>
              {session && (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => {
                    setMoreOpen(false);
                    onLogout();
                  }}
                >
                  <LogOut size={15} />
                  <span>Sair</span>
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      <nav className="mobile-nav">
        {mobilePrimary.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              className={activeTab === item.id ? 'active' : ''}
              onClick={() => handleMobileSelect(item.id)}
            >
              <Icon size={18} />
              <span>{item.short}</span>
            </button>
          );
        })}
        <button
          type="button"
          className={moreOpen || isSecondaryActive ? 'active' : ''}
          onClick={() => setMoreOpen((v) => !v)}
          aria-expanded={moreOpen}
        >
          <MoreHorizontal size={18} />
          <span>Mais</span>
        </button>
      </nav>
    </>
  );
}
