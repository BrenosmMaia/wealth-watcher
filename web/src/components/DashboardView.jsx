import { ArrowDownRight, ArrowUpRight, Coins, PiggyBank, TrendingUp, Wallet } from 'lucide-react';
import { useMemo, useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  formatBRL,
  formatCompactBRL,
  formatDateBR,
  formatPct,
  getOperationBadgeClass,
} from '../utils/format';

function EvolutionTooltip({ active, payload, label, hideValues }) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload;
  if (!row) return null;
  const gainPos = row.gain >= 0;
  return (
    <div className="chart-tooltip">
      <div className="chart-tooltip-title">{label}</div>
      <div className="chart-tooltip-row">
        <span>Patrimônio Est.</span>
        <strong>{formatBRL(row.equity, hideValues)}</strong>
      </div>
      <div className="chart-tooltip-row">
        <span>Valor Aplicado</span>
        <strong>{formatBRL(row.invested, hideValues)}</strong>
      </div>
      <div className="chart-tooltip-row">
        <span>Resultado</span>
        <strong className={gainPos ? 'text-pos' : 'text-neg'}>
          {formatBRL(row.gain, hideValues)}
        </strong>
      </div>
      {(row.deposits > 0 || row.withdrawals > 0) && (
        <div className="chart-tooltip-row">
          <span>Fluxo do Mês</span>
          <strong>{formatBRL(row.net_flow, hideValues)}</strong>
        </div>
      )}
    </div>
  );
}

function FlowTooltip({ active, payload, label, hideValues }) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload;
  if (!row) return null;
  return (
    <div className="chart-tooltip">
      <div className="chart-tooltip-title">{label}</div>
      <div className="chart-tooltip-row">
        <span>Aplicações</span>
        <strong className="text-pos">{formatBRL(row.deposits, hideValues)}</strong>
      </div>
      <div className="chart-tooltip-row">
        <span>Resgates</span>
        <strong className="text-neg">{formatBRL(row.withdrawals, hideValues)}</strong>
      </div>
      <div className="chart-tooltip-row">
        <span>Saldo Líquido</span>
        <strong>{formatBRL(row.net_flow, hideValues)}</strong>
      </div>
    </div>
  );
}

export default function DashboardView({
  data,
  hideValues,
  onSelectAsset,
  onFilterByClass,
  onNavigate,
}) {
  const [range, setRange] = useState('ALL');
  const [allocMode, setAllocMode] = useState('category');
  const {
    summary,
    evolution = [],
    allocation_by_class = [],
    allocation_by_category = [],
    allocation_by_institution = [],
    positions = [],
    recent_transactions = [],
  } = data;

  const pieAllocation = useMemo(() => {
    if (allocMode === 'subcategory') {
      return allocation_by_category.flatMap((cat) => cat.subcategories || []);
    }
    return allocation_by_category.length > 0 ? allocation_by_category : allocation_by_class;
  }, [allocMode, allocation_by_category, allocation_by_class]);

  const filteredEvolution = useMemo(() => {
    if (range === '6M') return evolution.slice(-6);
    if (range === '1Y') return evolution.slice(-12);
    if (range === '2Y') return evolution.slice(-24);
    return evolution;
  }, [evolution, range]);

  const flowSeries = useMemo(() => evolution.slice(-15), [evolution]);
  const topHoldings = useMemo(() => positions.filter((p) => p.is_open).slice(0, 7), [positions]);
  const staleMarketPositions = useMemo(
    () =>
      positions.filter(
        (p) =>
          p.is_open &&
          p.price_source === 'last_tx' &&
          ['Ação', 'BDR', 'FII', 'ETF', 'Criptomoeda', 'Moeda'].includes(p.asset_type)
      ),
    [positions]
  );

  const unrealizedPos = summary.unrealized_pnl >= 0;
  const totalReturnPos = summary.total_return >= 0;
  const realizedIncomeTotal = summary.realized_pnl + summary.total_dividends;

  return (
    <>
      {staleMarketPositions.length > 0 && (
        <div className="ww-warning-banner" style={{ marginBottom: 16 }}>
          <div>
            <strong>Cotações pendentes:</strong> {staleMarketPositions.length} ativo(s) (
            {staleMarketPositions
              .slice(0, 3)
              .map((p) => p.short_name)
              .join(', ')}
            {staleMarketPositions.length > 3 ? '…' : ''}) estão usando o preço da última operação
            por falta de cotação de mercado. Clique em <strong>Atualizar Cotações</strong> ou edite
            o preço manualmente em Minha Carteira.
          </div>
        </div>
      )}

      {/* KPI Grid */}
      <div className="kpi-grid">
        <div className="kpi-card hero">
          <div className="kpi-top">
            <span>Patrimônio Total</span>
            <div className="kpi-icon">
              <Wallet size={17} />
            </div>
          </div>
          <div className="kpi-value mono">{formatBRL(summary.total_equity, hideValues)}</div>
          <div className="kpi-meta">
            <span className={`badge ${totalReturnPos ? 'badge-pos' : 'badge-neg'}`}>
              {totalReturnPos ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}
              {formatPct(summary.total_return_pct, true)} retorno total
            </span>
            <span>{summary.open_assets_count} ativos ativos</span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Total Aplicado (Custo)</span>
            <div
              className="kpi-icon"
              style={{ background: 'var(--info-soft)', color: 'var(--info)' }}
            >
              <PiggyBank size={17} />
            </div>
          </div>
          <div className="kpi-value mono">{formatBRL(summary.total_cost_basis, hideValues)}</div>
          <div className="kpi-meta">
            <span>{summary.institutions_count} instituições</span>
            <span>·</span>
            <span>{summary.transactions_count} movimentações</span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Lucro Não Realizado</span>
            <div
              className="kpi-icon"
              style={{
                background: unrealizedPos ? 'var(--positive-soft)' : 'var(--negative-soft)',
                color: unrealizedPos ? 'var(--positive)' : 'var(--negative)',
              }}
            >
              <TrendingUp size={17} />
            </div>
          </div>
          <div className={`kpi-value mono ${unrealizedPos ? 'text-pos' : 'text-neg'}`}>
            {formatBRL(summary.unrealized_pnl, hideValues)}
          </div>
          <div className="kpi-meta">
            <span className={`badge ${unrealizedPos ? 'badge-pos' : 'badge-neg'}`}>
              {formatPct(summary.unrealized_pnl_pct, true)} sobre o custo
            </span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Realizado + Proventos</span>
            <div
              className="kpi-icon"
              style={{ background: 'var(--warning-soft)', color: 'var(--warning)' }}
            >
              <Coins size={17} />
            </div>
          </div>
          <div className={`kpi-value mono ${realizedIncomeTotal >= 0 ? 'text-pos' : 'text-neg'}`}>
            {formatBRL(realizedIncomeTotal, hideValues)}
          </div>
          <div className="kpi-meta">
            <span>Vendas: {formatBRL(summary.realized_pnl, hideValues)}</span>
            <span>·</span>
            <span>Proventos: {formatBRL(summary.total_dividends, hideValues)}</span>
          </div>
        </div>
      </div>

      {/* Main Charts Row */}
      <div className="grid-2-1">
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Evolução Patrimonial</div>
              <div className="card-subtitle">
                Patrimônio estimado vs. valor aplicado acumulado ao longo do tempo
              </div>
            </div>
            <div className="segmented">
              {[
                { id: '6M', label: '6M' },
                { id: '1Y', label: '1A' },
                { id: '2Y', label: '2A' },
                { id: 'ALL', label: 'Tudo' },
              ].map((opt) => (
                <button
                  type="button"
                  key={opt.id}
                  className={range === opt.id ? 'active' : ''}
                  onClick={() => setRange(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div style={{ width: '100%', height: 295 }}>
            <ResponsiveContainer>
              <AreaChart
                data={filteredEvolution}
                margin={{ top: 8, right: 10, left: 4, bottom: 0 }}
              >
                <defs>
                  <linearGradient id="equityGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10b981" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="#10b981" stopOpacity={0.01} />
                  </linearGradient>
                </defs>
                <CartesianGrid
                  strokeDasharray="3 3"
                  stroke="rgba(148,163,184,0.12)"
                  vertical={false}
                />
                <XAxis
                  dataKey="label"
                  tick={{ fill: '#94a3b8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  minTickGap={22}
                />
                <YAxis
                  tickFormatter={(v) => formatCompactBRL(v, hideValues)}
                  tick={{ fill: '#94a3b8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  width={68}
                />
                <Tooltip content={<EvolutionTooltip hideValues={hideValues} />} />
                <Area
                  type="monotone"
                  dataKey="equity"
                  name="Patrimônio"
                  stroke="#10b981"
                  strokeWidth={2.4}
                  fill="url(#equityGrad)"
                />
                <Area
                  type="monotone"
                  dataKey="invested"
                  name="Valor Aplicado"
                  stroke="#6366f1"
                  strokeWidth={2}
                  strokeDasharray="5 4"
                  fill="none"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Allocation Donut */}
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Alocação por Categoria</div>
              <div className="card-subtitle">Clique na categoria ou subcategoria para filtrar</div>
            </div>
            <div style={{ display: 'inline-flex', gap: 4 }}>
              <button
                type="button"
                className={`btn btn-sm ${allocMode === 'category' ? 'btn-primary' : ''}`}
                onClick={() => setAllocMode('category')}
              >
                Categoria
              </button>
              <button
                type="button"
                className={`btn btn-sm ${allocMode === 'subcategory' ? 'btn-primary' : ''}`}
                onClick={() => setAllocMode('subcategory')}
              >
                Subcategoria
              </button>
            </div>
          </div>

          <div style={{ width: '100%', height: 185 }}>
            <ResponsiveContainer>
              <PieChart>
                <Pie
                  data={pieAllocation}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  innerRadius={56}
                  outerRadius={82}
                  paddingAngle={2.5}
                  stroke="none"
                >
                  {pieAllocation.map((entry) => (
                    <Cell
                      key={`${entry.category || ''}-${entry.name}`}
                      fill={entry.color}
                      style={{ cursor: 'pointer' }}
                      onClick={() =>
                        onFilterByClass(
                          entry.category
                            ? { category: entry.category, subcategory: entry.name }
                            : { category: entry.name, subcategory: 'all' }
                        )
                      }
                    />
                  ))}
                </Pie>
                <Tooltip
                  formatter={(value) => formatBRL(value, hideValues)}
                  contentStyle={{
                    background: 'var(--bg-surface-elevated)',
                    border: '1px solid var(--border-strong)',
                    borderRadius: 10,
                    color: 'var(--text-primary)',
                    fontSize: 12,
                  }}
                />
              </PieChart>
            </ResponsiveContainer>
          </div>

          <div className="alloc-list">
            {allocation_by_category.map((cat) => (
              <div key={cat.name} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <button
                  type="button"
                  className="alloc-item"
                  style={{
                    width: '100%',
                    textAlign: 'left',
                    border: 'none',
                    background: 'transparent',
                    font: 'inherit',
                    color: 'inherit',
                  }}
                  onClick={() => onFilterByClass({ category: cat.name, subcategory: 'all' })}
                >
                  <div className="alloc-item-top">
                    <span className="alloc-item-name">
                      <span className="asset-dot" style={{ background: cat.color }} />
                      {cat.name}
                    </span>
                    <span className="mono" style={{ fontSize: 12 }}>
                      <strong>{formatPct(cat.pct)}</strong> · {formatBRL(cat.value, hideValues)}
                    </span>
                  </div>
                  <div className="progress-track">
                    <div
                      className="progress-fill"
                      style={{ width: `${Math.min(100, cat.pct)}%`, background: cat.color }}
                    />
                  </div>
                </button>
                {cat.subcategories?.length > 0 && (
                  <div
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 3,
                      paddingLeft: 18,
                      borderLeft: '2px solid var(--border-subtle)',
                      marginLeft: 8,
                    }}
                  >
                    {cat.subcategories.map((sub) => (
                      <button
                        key={`${cat.name}-${sub.name}`}
                        type="button"
                        onClick={() =>
                          onFilterByClass({ category: cat.name, subcategory: sub.name })
                        }
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          background: 'transparent',
                          border: 'none',
                          color: 'var(--text-secondary)',
                          fontSize: 11.5,
                          padding: '3px 6px',
                          borderRadius: 6,
                          cursor: 'pointer',
                          textAlign: 'left',
                        }}
                      >
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                          <span
                            className="asset-dot"
                            style={{ background: sub.color, width: 7, height: 7 }}
                          />
                          {sub.name}
                        </span>
                        <span className="mono">
                          {formatPct(sub.pct)} · {formatBRL(sub.value, hideValues)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Cashflow & Institutions */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Aportes vs. Resgates Mensais</div>
              <div className="card-subtitle">Últimos 15 meses de movimentação financeira</div>
            </div>
          </div>
          <div style={{ width: '100%', height: 235 }}>
            <ResponsiveContainer>
              <BarChart data={flowSeries} margin={{ top: 6, right: 8, left: 4, bottom: 0 }}>
                <CartesianGrid
                  strokeDasharray="3 3"
                  stroke="rgba(148,163,184,0.12)"
                  vertical={false}
                />
                <XAxis
                  dataKey="label"
                  tick={{ fill: '#94a3b8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <YAxis
                  tickFormatter={(v) => formatCompactBRL(v, hideValues)}
                  tick={{ fill: '#94a3b8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  width={62}
                />
                <Tooltip content={<FlowTooltip hideValues={hideValues} />} />
                <Bar dataKey="deposits" name="Aplicações" fill="#10b981" radius={[5, 5, 0, 0]} />
                <Bar dataKey="withdrawals" name="Resgates" fill="#f43f5e" radius={[5, 5, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Custódia por Instituição</div>
              <div className="card-subtitle">Concentração patrimonial em corretoras e bancos</div>
            </div>
          </div>
          <div className="alloc-list" style={{ marginTop: 4 }}>
            {allocation_by_institution.map((inst) => (
              <div key={inst.name} className="alloc-item" style={{ cursor: 'default' }}>
                <div className="alloc-item-top">
                  <span className="alloc-item-name">
                    <span className="asset-dot" style={{ background: inst.color }} />
                    {inst.name}
                    <span className="text-muted" style={{ fontWeight: 500, fontSize: 11.5 }}>
                      ({inst.count} {inst.count === 1 ? 'ativo' : 'ativos'})
                    </span>
                  </span>
                  <span className="mono" style={{ fontSize: 12.5 }}>
                    <strong>{formatBRL(inst.value, hideValues)}</strong> ({formatPct(inst.pct)})
                  </span>
                </div>
                <div className="progress-track" style={{ height: 8 }}>
                  <div
                    className="progress-fill"
                    style={{ width: `${Math.min(100, inst.pct)}%`, background: inst.color }}
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Top Holdings & Recent Transactions */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Maiores Posições</div>
              <div className="card-subtitle">Clique em um ativo para abrir o raio-X completo</div>
            </div>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => onNavigate('positions')}
            >
              Ver todas →
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Ativo</th>
                  <th className="num">Saldo</th>
                  <th className="num">Peso</th>
                  <th className="num">Retorno</th>
                </tr>
              </thead>
              <tbody>
                {topHoldings.map((pos) => {
                  const isPos = pos.unrealized_pnl >= 0;
                  return (
                    <tr
                      key={pos.product}
                      className="clickable"
                      onClick={() => onSelectAsset(pos.product)}
                    >
                      <td>
                        <div className="asset-cell">
                          <span className="asset-dot" style={{ background: pos.color }} />
                          <div>
                            <div className="asset-name">{pos.short_name}</div>
                            <div className="asset-sub">
                              {pos.asset_type} · {pos.institution}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="num">
                        <strong>{formatBRL(pos.current_value, hideValues)}</strong>
                      </td>
                      <td className="num">{formatPct(pos.weight_pct)}</td>
                      <td className="num">
                        <span className={`badge ${isPos ? 'badge-pos' : 'badge-neg'}`}>
                          {formatPct(pos.unrealized_pnl_pct, true)}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Últimas Movimentações</div>
              <div className="card-subtitle">Lançamentos mais recentes no extrato</div>
            </div>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => onNavigate('transactions')}
            >
              Ver extrato →
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Data</th>
                  <th>Ativo</th>
                  <th>Operação</th>
                  <th className="num">Total</th>
                </tr>
              </thead>
              <tbody>
                {recent_transactions.map((tx) => (
                  <tr key={tx.id} className="clickable" onClick={() => onSelectAsset(tx.product)}>
                    <td className="mono" style={{ fontSize: 12 }}>
                      {formatDateBR(tx.date)}
                    </td>
                    <td>
                      <div className="asset-name" style={{ fontSize: 12.5 }}>
                        {tx.product.length > 28 ? `${tx.product.slice(0, 28)}…` : tx.product}
                      </div>
                      <div className="asset-sub">{tx.institution}</div>
                    </td>
                    <td>
                      <span className={`badge ${getOperationBadgeClass(tx.operation)}`}>
                        {tx.operation}
                      </span>
                    </td>
                    <td className="num">
                      <strong>{formatBRL(tx.total_value, hideValues)}</strong>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  );
}
