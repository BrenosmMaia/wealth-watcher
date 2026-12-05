import {
  ArrowLeftRight,
  Briefcase,
  Coins,
  Eye,
  EyeOff,
  LayoutDashboard,
  LineChart,
  Moon,
  Scale,
  Settings,
  Sun,
  TrendingUp,
} from 'lucide-react';
import { formatBRL, formatPct } from '../utils/format.js';

export const NAV_ITEMS = [
  { id: 'dashboard', label: 'Visão Geral', short: 'Início', icon: LayoutDashboard },
  { id: 'performance', label: 'Rentabilidade', short: 'Rentab.', icon: LineChart },
  { id: 'positions', label: 'Minha Carteira', short: 'Carteira', icon: Briefcase },
  { id: 'transactions', label: 'Lançamentos', short: 'Extrato', icon: ArrowLeftRight },
  { id: 'rebalance', label: 'Rebalanceamento', short: 'Metas', icon: Scale },
  { id: 'income', label: 'Proventos & Vendas', short: 'Proventos', icon: Coins },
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
}) {
  const isPositive = (summary?.total_return_pct || 0) >= 0;

  return (
    <>
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon">
            <TrendingUp size={20} strokeWidth={2.5} />
          </div>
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
