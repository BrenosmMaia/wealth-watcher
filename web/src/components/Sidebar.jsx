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
  Scale,
  Settings,
  Sun,
} from 'lucide-react';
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
  const isPositive = (summary?.total_return_pct || 0) >= 0;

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

      <nav className="mobile-nav">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              className={activeTab === item.id ? 'active' : ''}
              onClick={() => onSelectTab(item.id)}
            >
              <Icon size={18} />
              <span>{item.short}</span>
            </button>
          );
        })}
      </nav>
    </>
  );
}
