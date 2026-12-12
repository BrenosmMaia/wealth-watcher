import { Activity, Award, ShieldAlert, TrendingDown, TrendingUp } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import { formatPct } from '../utils/format';

const PRESET_PERIODS = [
  { id: 'all', label: 'Desde o início' },
  { id: '36m', label: 'Últimos 3 anos' },
  { id: '24m', label: 'Últimos 2 anos' },
  { id: '12m', label: 'Últimos 12 meses' },
  { id: 'ytd', label: 'No ano (YTD)' },
  { id: '6m', label: 'Últimos 6 meses' },
];

const SERIES_CONFIG = [
  { key: 'portfolio', label: 'Carteira', color: '#6366f1', width: 2.8 },
  { key: 'cdi', label: 'CDI', color: '#10b981', width: 2 },
  { key: 'ipca', label: 'IPCA', color: '#f59e0b', width: 1.8 },
  { key: 'ibov', label: 'IBOVESPA', color: '#38bdf8', width: 1.8 },
  { key: 'sp500', label: 'S&P 500', color: '#ec4899', width: 1.8 },
];

const DEFAULT_BAR_SERIES = {
  portfolio: true,
  cdi: false,
  ipca: false,
  ibov: false,
  sp500: false,
};

const SOURCE_LABELS = {
  live: 'Mercado (Yahoo)',
  configured: 'Taxa configurada',
  estimated: 'Estimado (offline)',
  unavailable: 'Indisponível',
};

function formatRatio(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return '0,00';
  return Number(value).toFixed(2).replace('.', ',');
}

function buildMonthlyBarData(monthlyTable, limit = 10) {
  return monthlyTable
    .slice(0, limit)
    .reverse()
    .map((row) => ({
      key: row.month,
      label: row.label,
      portfolio: row.portfolio_pct,
      cdi: row.cdi_pct,
      ipca: row.ipca_pct,
      ibov: row.ibov_pct,
      sp500: row.sp500_pct,
    }));
}

function buildYearlyBarData(monthlyTable) {
  const chronological = [...monthlyTable].reverse();
  const byYear = new Map();

  for (const row of chronological) {
    const year = String(row.month || '').slice(0, 4);
    if (!year) continue;
    if (!byYear.has(year)) {
      byYear.set(year, {
        key: year,
        label: year,
        portfolio: 1,
        cdi: 1,
        ipca: 1,
        ibov: 1,
        sp500: 1,
      });
    }
    const acc = byYear.get(year);
    acc.portfolio *= 1 + Number(row.portfolio_pct || 0) / 100;
    acc.cdi *= 1 + Number(row.cdi_pct || 0) / 100;
    acc.ipca *= 1 + Number(row.ipca_pct || 0) / 100;
    acc.ibov *= 1 + Number(row.ibov_pct || 0) / 100;
    acc.sp500 *= 1 + Number(row.sp500_pct || 0) / 100;
  }

  return Array.from(byYear.values()).map((acc) => ({
    key: acc.key,
    label: acc.label,
    portfolio: Number(((acc.portfolio - 1) * 100).toFixed(2)),
    cdi: Number(((acc.cdi - 1) * 100).toFixed(2)),
    ipca: Number(((acc.ipca - 1) * 100).toFixed(2)),
    ibov: Number(((acc.ibov - 1) * 100).toFixed(2)),
    sp500: Number(((acc.sp500 - 1) * 100).toFixed(2)),
  }));
}

function ReturnBarChartCard({
  title,
  subtitle,
  emptyMessage,
  chartData,
  visibleSeries,
  onToggleSeries,
}) {
  const hasBenchmarks = SERIES_CONFIG.some((s) => s.key !== 'portfolio' && visibleSeries[s.key]);

  return (
    <div className="card">
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
          marginBottom: 16,
        }}
      >
        <div>
          <h3 className="card-title">{title}</h3>
          <p className="card-sub">{subtitle}</p>
        </div>
        <div className="filter-bar">
          {SERIES_CONFIG.map((s) => (
            <button
              key={s.key}
              type="button"
              className="btn btn-sm"
              onClick={() => onToggleSeries(s.key)}
              style={{
                opacity: visibleSeries[s.key] ? 1 : 0.42,
                borderColor: visibleSeries[s.key] ? s.color : undefined,
              }}
            >
              <span className="asset-dot" style={{ background: s.color }} />
              <span>{s.label}</span>
            </button>
          ))}
        </div>
      </div>

      {chartData.length === 0 ? (
        <div style={{ textAlign: 'center', padding: 48, color: 'var(--text-secondary)' }}>
          {emptyMessage}
        </div>
      ) : (
        <div style={{ width: '100%', height: 300 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
              <CartesianGrid
                strokeDasharray="3 3"
                stroke="rgba(148,163,184,0.14)"
                vertical={false}
              />
              <XAxis
                dataKey="label"
                tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
                axisLine={{ stroke: 'var(--border-strong)' }}
              />
              <YAxis
                tickFormatter={(v) => `${v}%`}
                tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
                axisLine={{ stroke: 'var(--border-strong)' }}
                width={56}
              />
              <ReferenceLine y={0} stroke="rgba(148,163,184,0.35)" />
              <Tooltip
                cursor={{ fill: 'rgba(148,163,184,0.08)' }}
                contentStyle={{
                  background: 'var(--bg-surface-elevated)',
                  border: '1px solid var(--border-strong)',
                  borderRadius: 10,
                  color: 'var(--text-primary)',
                }}
                formatter={(value, name) => {
                  const cfg = SERIES_CONFIG.find((c) => c.key === name);
                  return [formatPct(value, true), cfg?.label || name];
                }}
              />
              {SERIES_CONFIG.map((s) => {
                if (!visibleSeries[s.key]) return null;
                if (s.key === 'portfolio' && !hasBenchmarks) {
                  return (
                    <Bar
                      key={s.key}
                      dataKey={s.key}
                      name={s.key}
                      radius={[5, 5, 0, 0]}
                      maxBarSize={44}
                    >
                      {chartData.map((entry) => (
                        <Cell key={entry.key} fill={entry.portfolio >= 0 ? '#10b981' : '#f43f5e'} />
                      ))}
                    </Bar>
                  );
                }
                return (
                  <Bar
                    key={s.key}
                    dataKey={s.key}
                    name={s.key}
                    fill={s.color}
                    radius={[5, 5, 0, 0]}
                    maxBarSize={32}
                  />
                );
              })}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}

const performanceCache = new Map();

export function clearPerformanceCache() {
  performanceCache.clear();
}

export default function PerformanceView({ refreshKey }) {
  const [period, setPeriod] = useState('all');
  const [customFrom, setCustomFrom] = useState('');
  const [customTo, setCustomTo] = useState('');
  const cacheKey = `${refreshKey}:${period}:${period === 'custom' ? `${customFrom}:${customTo}` : ''}`;
  const [data, setData] = useState(() => performanceCache.get(cacheKey) || null);
  const [loading, setLoading] = useState(() => !performanceCache.has(cacheKey));
  const [error, setError] = useState(null);
  const [visibleSeries, setVisibleSeries] = useState({
    portfolio: true,
    cdi: true,
    ipca: true,
    ibov: true,
    sp500: true,
  });
  const [monthlyBarSeries, setMonthlyBarSeries] = useState(DEFAULT_BAR_SERIES);
  const [yearlyBarSeries, setYearlyBarSeries] = useState(DEFAULT_BAR_SERIES);

  const loadPerformance = useCallback(async () => {
    const rangeKey = period === 'custom' ? `${customFrom}:${customTo}` : '';
    const key = `${refreshKey}:${period}:${rangeKey}`;
    const cached = performanceCache.get(key);
    if (cached) {
      setData(cached);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await api.getPerformance(
        period,
        period === 'custom' ? { dateFrom: customFrom, dateTo: customTo } : {}
      );
      for (const existingKey of performanceCache.keys()) {
        if (!existingKey.startsWith(`${refreshKey}:`)) {
          performanceCache.delete(existingKey);
        }
      }
      performanceCache.set(key, res);
      setData(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [period, refreshKey, customFrom, customTo]);

  useEffect(() => {
    loadPerformance();
  }, [loadPerformance]);

  const toggleSeries = (key) => {
    if (key === 'portfolio') return;
    setVisibleSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const toggleMonthlyBarSeries = (key) => {
    if (key === 'portfolio') return;
    setMonthlyBarSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const toggleYearlyBarSeries = (key) => {
    if (key === 'portfolio') return;
    setYearlyBarSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const monthlyTable = data?.monthly_table || [];
  const monthlyBarData = useMemo(() => buildMonthlyBarData(monthlyTable, 10), [monthlyTable]);
  const yearlyBarData = useMemo(() => buildYearlyBarData(monthlyTable), [monthlyTable]);

  if (loading && !data) {
    return (
      <div
        className="card"
        style={{ textAlign: 'center', padding: 64, color: 'var(--text-muted)' }}
      >
        Calculando rentabilidade e benchmarks...
      </div>
    );
  }

  if (error) {
    return (
      <div className="card" style={{ textAlign: 'center', padding: 48, color: 'var(--negative)' }}>
        Erro ao carregar rentabilidade: {error}
      </div>
    );
  }

  const metrics = data?.metrics || {};
  const benchmarks = data?.benchmarks || [];
  const unavailableBenchmarks = data?.unavailable_benchmarks || [];
  const series = data?.series || [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {unavailableBenchmarks.length > 0 && (
        <div className="ww-warning-banner">
          <div>
            <strong>Benchmarks indisponíveis no momento:</strong> {unavailableBenchmarks.join(', ')}{' '}
            não retornaram dados do provedor e foram omitidos do gráfico para evitar valores
            estimados.
          </div>
        </div>
      )}
      <div
        className="card"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 12,
          padding: '14px 20px',
        }}
      >
        <div>
          <div style={{ fontWeight: 700, fontSize: '0.95rem' }}>Período de Análise</div>
          <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
            Retorno ponderado pelo tempo (Modified Dietz) em {data?.months_count || 0} meses
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <label
            htmlFor="perf-period-select"
            className="text-muted"
            style={{ fontSize: '0.8rem', fontWeight: 600 }}
          >
            Período
          </label>
          <select
            id="perf-period-select"
            className="select"
            style={{ width: 'auto', minWidth: 170, padding: '6px 12px', fontSize: '0.84rem' }}
            value={period === 'custom' ? '' : period}
            onChange={(e) => {
              if (e.target.value) setPeriod(e.target.value);
            }}
          >
            {period === 'custom' && (
              <option value="" disabled>
                Período personalizado
              </option>
            )}
            {PRESET_PERIODS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            className={`btn btn-sm ${period === 'custom' ? 'btn-primary' : ''}`}
            onClick={() => setPeriod((prev) => (prev === 'custom' ? 'all' : 'custom'))}
          >
            Personalizado
          </button>
        </div>
        {period === 'custom' && (
          <div
            style={{
              width: '100%',
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              flexWrap: 'wrap',
              paddingTop: 10,
              borderTop: '1px solid var(--border-subtle)',
            }}
          >
            <label
              htmlFor="perf-custom-from"
              className="text-muted"
              style={{ fontSize: '0.8rem', fontWeight: 600 }}
            >
              De
            </label>
            <input
              id="perf-custom-from"
              type="month"
              className="input mono"
              style={{ width: 155, padding: '6px 10px' }}
              value={customFrom}
              onChange={(e) => setCustomFrom(e.target.value)}
            />
            <label
              htmlFor="perf-custom-to"
              className="text-muted"
              style={{ fontSize: '0.8rem', fontWeight: 600 }}
            >
              Até
            </label>
            <input
              id="perf-custom-to"
              type="month"
              className="input mono"
              style={{ width: 155, padding: '6px 10px' }}
              value={customTo}
              onChange={(e) => setCustomTo(e.target.value)}
            />
          </div>
        )}
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">Retorno Acumulado</span>
            <TrendingUp size={16} color="var(--accent)" />
          </div>
          <div
            className={`kpi-value mono ${metrics.total_return_pct >= 0 ? 'text-pos' : 'text-neg'}`}
          >
            {formatPct(metrics.total_return_pct, true)}
          </div>
          <div className="kpi-sub">
            Anualizado (CAGR): <strong>{formatPct(metrics.annualized_return_pct, true)}</strong>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">% do CDI</span>
            <Award size={16} color="var(--positive)" />
          </div>
          <div className="kpi-value mono">{formatRatio(metrics.pct_of_cdi)}%</div>
          <div className="kpi-sub">
            Retorno real (IPCA): <strong>{formatPct(metrics.real_return_pct, true)}</strong>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">Volatilidade (a.a.)</span>
            <Activity size={16} color="var(--warning)" />
          </div>
          <div className="kpi-value mono">{formatPct(metrics.volatility_annual_pct, false)}</div>
          <div className="kpi-sub">
            Beta vs IBOV: <strong>{formatRatio(metrics.beta_ibov)}</strong>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-header">
            <span className="kpi-label">Índice de Sharpe</span>
            <ShieldAlert size={16} color="var(--info)" />
          </div>
          <div className="kpi-value mono">{formatRatio(metrics.sharpe_ratio)}</div>
          <div className="kpi-sub">
            Sortino: <strong>{formatRatio(metrics.sortino_ratio)}</strong> · Drawdown:{' '}
            <strong className="text-neg">{formatPct(metrics.max_drawdown_pct, false)}</strong>
          </div>
        </div>
      </div>

      <div className="card">
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 12,
            marginBottom: 16,
          }}
        >
          <div>
            <h3 className="card-title">Carteira vs Benchmarks (Retorno Acumulado %)</h3>
            <p className="card-sub">
              Clique nos índices para exibir ou ocultar da comparação acumulada
            </p>
          </div>
          <div className="filter-bar">
            {SERIES_CONFIG.map((s) => (
              <button
                key={s.key}
                type="button"
                className="btn btn-sm"
                onClick={() => toggleSeries(s.key)}
                style={{
                  opacity: visibleSeries[s.key] ? 1 : 0.42,
                  borderColor: visibleSeries[s.key] ? s.color : undefined,
                }}
              >
                <span className="asset-dot" style={{ background: s.color }} />
                <span>{s.label}</span>
              </button>
            ))}
          </div>
        </div>

        {series.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 48, color: 'var(--text-secondary)' }}>
            Sem histórico mensal suficiente para exibir o gráfico.
          </div>
        ) : (
          <div style={{ width: '100%', height: 340 }}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={series} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.14)" />
                <XAxis
                  dataKey="label"
                  tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
                  axisLine={{ stroke: 'var(--border-strong)' }}
                />
                <YAxis
                  tickFormatter={(v) => `${v}%`}
                  tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
                  axisLine={{ stroke: 'var(--border-strong)' }}
                  width={56}
                />
                <Tooltip
                  contentStyle={{
                    background: 'var(--bg-surface-elevated)',
                    border: '1px solid var(--border-strong)',
                    borderRadius: 10,
                    color: 'var(--text-primary)',
                  }}
                  formatter={(value, name) => {
                    const cfg = SERIES_CONFIG.find((c) => c.key === name);
                    return [`${Number(value).toFixed(2)}%`, cfg?.label || name];
                  }}
                />
                {SERIES_CONFIG.map(
                  (s) =>
                    visibleSeries[s.key] && (
                      <Line
                        key={s.key}
                        type="monotone"
                        dataKey={s.key}
                        name={s.key}
                        stroke={s.color}
                        strokeWidth={s.width}
                        dot={false}
                        activeDot={{ r: 4 }}
                      />
                    )
                )}
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      <div className="grid-2-1">
        <div className="card">
          <h3 className="card-title">Comparativo com Benchmarks</h3>
          <p className="card-sub" style={{ marginBottom: 14 }}>
            Desempenho acumulado, anualizado e alpha (diferença) da carteira no período
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Índice</th>
                  <th className="num">Acumulado</th>
                  <th className="num">Anualizado</th>
                  <th className="num">Carteira vs Índice</th>
                  <th>Fonte</th>
                </tr>
              </thead>
              <tbody>
                {benchmarks.map((b) => (
                  <tr key={b.key}>
                    <td>
                      <strong>{b.name}</strong>
                    </td>
                    <td className="num">
                      {b.total_return_pct === null || b.total_return_pct === undefined
                        ? '—'
                        : formatPct(b.total_return_pct, true)}
                    </td>
                    <td className="num">
                      {b.annualized_return_pct === null || b.annualized_return_pct === undefined
                        ? '—'
                        : formatPct(b.annualized_return_pct, true)}
                    </td>
                    <td
                      className={`num ${
                        b.alpha_pct === null || b.alpha_pct === undefined
                          ? 'text-muted'
                          : b.alpha_pct >= 0
                            ? 'text-pos'
                            : 'text-neg'
                      }`}
                    >
                      <strong>
                        {b.alpha_pct === null || b.alpha_pct === undefined
                          ? '—'
                          : formatPct(b.alpha_pct, true)}
                      </strong>
                    </td>
                    <td>
                      <span className="badge badge-neutral">
                        {SOURCE_LABELS[b.source] || b.source}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <h3 className="card-title">Métricas de Risco & Consistência</h3>
          <p className="card-sub" style={{ marginBottom: 14 }}>
            Indicadores quantitativos calculados sobre os retornos mensais
          </p>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, fontSize: '0.86rem' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span className="text-muted">Volatilidade Anualizada</span>
              <strong className="mono">{formatPct(metrics.volatility_annual_pct, false)}</strong>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span className="text-muted">Índice de Sharpe (vs CDI)</span>
              <strong className="mono">{formatRatio(metrics.sharpe_ratio)}</strong>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span className="text-muted">Índice de Sortino (vs CDI)</span>
              <strong className="mono">{formatRatio(metrics.sortino_ratio)}</strong>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span className="text-muted">Máximo Drawdown</span>
              <strong className="mono text-neg">
                <TrendingDown size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
                {formatPct(metrics.max_drawdown_pct, false)}
              </strong>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span className="text-muted">Beta vs IBOVESPA</span>
              <strong className="mono">{formatRatio(metrics.beta_ibov)}</strong>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span className="text-muted">Meses Positivos / Negativos</span>
              <strong className="mono">
                <span className="text-pos">{metrics.positive_months || 0}</span> /{' '}
                <span className="text-neg">{metrics.negative_months || 0}</span>
              </strong>
            </div>
            {metrics.best_month && (
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span className="text-muted">Melhor Mês ({metrics.best_month.label})</span>
                <strong className="mono text-pos">
                  {formatPct(metrics.best_month.return_pct, true)}
                </strong>
              </div>
            )}
            {metrics.worst_month && (
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span className="text-muted">Pior Mês ({metrics.worst_month.label})</span>
                <strong className="mono text-neg">
                  {formatPct(metrics.worst_month.return_pct, true)}
                </strong>
              </div>
            )}
          </div>
        </div>
      </div>

      <ReturnBarChartCard
        title="Rentabilidade Mensal (Últimos 10 Meses)"
        subtitle="Clique nos benchmarks para comparar as barras de cada mês"
        emptyMessage="Sem histórico mensal suficiente para exibir o gráfico."
        chartData={monthlyBarData}
        visibleSeries={monthlyBarSeries}
        onToggleSeries={toggleMonthlyBarSeries}
      />

      <ReturnBarChartCard
        title="Rentabilidade por Ano"
        subtitle="Retorno composto anual — clique nos benchmarks para comparar ano a ano"
        emptyMessage="Sem histórico anual suficiente para exibir o gráfico."
        chartData={yearlyBarData}
        visibleSeries={yearlyBarSeries}
        onToggleSeries={toggleYearlyBarSeries}
      />
    </div>
  );
}
