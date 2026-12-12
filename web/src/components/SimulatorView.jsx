import { Briefcase, FlaskConical, RefreshCw, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import { formatBRL, formatDateBR, formatPct } from '../utils/format';
import PortfolioSimulatorView from './PortfolioSimulatorView';
import SimulatorForm from './SimulatorForm';

const STORAGE_KEY = 'ww_simulator_items_v1';
const LINE_COLORS = [
  '#6366f1',
  '#10b981',
  '#f59e0b',
  '#ec4899',
  '#38bdf8',
  '#a855f7',
  '#ef4444',
  '#14b8a6',
];
const BENCHMARK_STYLES = {
  cdi: { label: 'CDI', color: '#64748b' },
  ibov: { label: 'Ibovespa', color: '#0ea5e9' },
};

function loadStoredItems() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function buildMergedChartData(simResult, metric, includeCdi, includeIbov) {
  if (!simResult?.items?.length) return [];
  const byDate = new Map();
  const baseAmount = simResult.items[0]?.invested_amount || 1000;

  const ensureRow = (dateStr) => {
    if (!byDate.has(dateStr)) {
      byDate.set(dateStr, { date: dateStr });
    }
    return byDate.get(dateStr);
  };

  for (const item of simResult.items) {
    for (const pt of item.points || []) {
      const row = ensureRow(pt.date);
      row[item.id] = metric === 'value' ? pt.value : pt.return_pct;
    }
  }

  const addBenchmark = (key, enabled) => {
    if (!enabled) return;
    const pts = simResult.benchmarks?.[key] || [];
    for (const pt of pts) {
      const row = ensureRow(pt.date);
      row[`bench_${key}`] =
        metric === 'value'
          ? pt.value === undefined
            ? Number((baseAmount * (1 + pt.return_pct / 100)).toFixed(2))
            : pt.value
          : pt.return_pct;
    }
  };

  addBenchmark('cdi', includeCdi);
  addBenchmark('ibov', includeIbov);

  return Array.from(byDate.values()).sort((a, b) => a.date.localeCompare(b.date));
}

function SimulatorTooltip({ active, payload, label, metric, hideValues }) {
  if (!active || !payload?.length) return null;
  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-strong)',
        borderRadius: 10,
        padding: '10px 12px',
        boxShadow: 'var(--shadow-card)',
        fontSize: '0.82rem',
      }}
    >
      <div className="mono" style={{ fontWeight: 600, marginBottom: 6 }}>
        {formatDateBR(label)}
      </div>
      {payload.map((entry) => (
        <div
          key={entry.dataKey}
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 14,
            marginTop: 3,
          }}
        >
          <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: '50%',
                background: entry.color,
                display: 'inline-block',
              }}
            />
            <span>{entry.name}</span>
          </span>
          <strong className="mono">
            {metric === 'value' ? formatBRL(entry.value, hideValues) : formatPct(entry.value, true)}
          </strong>
        </div>
      ))}
    </div>
  );
}

function SimulatorComparisonTable({ resultItems, hideValues, onRemove }) {
  return (
    <div className="table-wrap" style={{ marginTop: 18 }}>
      <table className="table">
        <thead>
          <tr>
            <th>Ativo</th>
            <th>Tipo</th>
            <th>Compra</th>
            <th style={{ textAlign: 'right' }}>Investido</th>
            <th style={{ textAlign: 'right' }}>Preço Inicial → Atual</th>
            <th style={{ textAlign: 'right' }}>Valor Atual</th>
            <th style={{ textAlign: 'right' }}>Resultado</th>
            <th style={{ textAlign: 'right' }}>Rentabilidade</th>
            <th style={{ textAlign: 'right' }} />
          </tr>
        </thead>
        <tbody>
          {resultItems.map((item, idx) => {
            const isPos = item.return_pct >= 0;
            const color = LINE_COLORS[idx % LINE_COLORS.length];
            return (
              <tr key={item.id}>
                <td>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span
                      style={{
                        width: 10,
                        height: 10,
                        borderRadius: '50%',
                        background: color,
                        flexShrink: 0,
                      }}
                    />
                    <div>
                      <strong className="mono">{item.label}</strong>
                      {item.used_custom_price && (
                        <span className="text-muted" style={{ fontSize: '0.72rem', marginLeft: 6 }}>
                          (preço manual)
                        </span>
                      )}
                    </div>
                  </div>
                </td>
                <td>{item.asset_kind}</td>
                <td className="mono">{formatDateBR(item.effective_date)}</td>
                <td className="mono" style={{ textAlign: 'right' }}>
                  <div>{formatBRL(item.total_invested ?? item.invested_amount, hideValues)}</div>
                  {item.monthly_contribution > 0 && (
                    <div className="text-muted" style={{ fontSize: '0.72rem' }}>
                      +{formatBRL(item.monthly_contribution, hideValues)}/mês
                    </div>
                  )}
                </td>
                <td className="mono" style={{ textAlign: 'right' }}>
                  {item.asset_kind === 'Renda Fixa'
                    ? '—'
                    : `${formatBRL(item.initial_price, hideValues)} → ${formatBRL(item.current_price, hideValues)}`}
                </td>
                <td className="mono" style={{ textAlign: 'right', fontWeight: 600 }}>
                  {formatBRL(item.final_value, hideValues)}
                </td>
                <td
                  className="mono"
                  style={{
                    textAlign: 'right',
                    color: isPos ? 'var(--positive)' : 'var(--negative)',
                  }}
                >
                  {item.profit_loss >= 0 ? '+' : ''}
                  {formatBRL(item.profit_loss, hideValues)}
                </td>
                <td style={{ textAlign: 'right' }}>
                  <span className={`pill ${isPos ? 'pill-pos' : 'pill-neg'}`}>
                    {formatPct(item.return_pct, true)}
                  </span>
                </td>
                <td style={{ textAlign: 'right' }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => onRemove(item.id)}
                    title={`Remover ${item.label}`}
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function SimulatorAssetChart({
  chartData,
  resultItems,
  metric,
  includeCdi,
  includeIbov,
  loading,
  hideValues,
}) {
  if (chartData.length === 0) {
    return (
      <div
        style={{
          textAlign: 'center',
          padding: '54px 20px',
          border: '1px dashed var(--border-strong)',
          borderRadius: 12,
          color: 'var(--text-muted)',
        }}
      >
        <FlaskConical size={28} style={{ opacity: 0.65, marginBottom: 10 }} />
        <div style={{ fontWeight: 600, color: 'var(--text-primary)', marginBottom: 4 }}>
          {loading ? 'Buscando histórico de mercado...' : 'Nenhum ativo na simulação ainda'}
        </div>
        <div style={{ fontSize: '0.85rem' }}>
          Adicione um ativo no formulário abaixo para ver quanto teria rendido desde a data
          escolhida.
        </div>
      </div>
    );
  }
  return (
    <div style={{ width: '100%', height: 340 }}>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={chartData} margin={{ top: 10, right: 16, left: 6, bottom: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" vertical={false} />
          <XAxis
            dataKey="date"
            tickFormatter={(v) => formatDateBR(v)}
            tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
            minTickGap={36}
          />
          <YAxis
            tickFormatter={(v) =>
              metric === 'value' ? formatBRL(v, hideValues) : `${Number(v).toFixed(0)}%`
            }
            tick={{ fill: 'var(--text-secondary)', fontSize: 11 }}
            width={metric === 'value' ? 84 : 52}
          />
          {metric === 'pct' && (
            <ReferenceLine y={0} stroke="var(--border-strong)" strokeDasharray="3 3" />
          )}
          <Tooltip content={<SimulatorTooltip metric={metric} hideValues={hideValues} />} />
          {resultItems.map((item, idx) => (
            <Line
              key={item.id}
              type="monotone"
              dataKey={item.id}
              name={`${item.label} (${formatDateBR(item.effective_date)})`}
              stroke={LINE_COLORS[idx % LINE_COLORS.length]}
              strokeWidth={2.4}
              dot={false}
              connectNulls
            />
          ))}
          {includeCdi && (
            <Line
              type="monotone"
              dataKey="bench_cdi"
              name={BENCHMARK_STYLES.cdi.label}
              stroke={BENCHMARK_STYLES.cdi.color}
              strokeWidth={1.8}
              strokeDasharray="5 4"
              dot={false}
              connectNulls
            />
          )}
          {includeIbov && (
            <Line
              type="monotone"
              dataKey="bench_ibov"
              name={BENCHMARK_STYLES.ibov.label}
              stroke={BENCHMARK_STYLES.ibov.color}
              strokeWidth={1.8}
              strokeDasharray="5 4"
              dot={false}
              connectNulls
            />
          )}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export default function SimulatorView({ hideValues, notify }) {
  const [subTab, setSubTab] = useState('assets');
  const [items, setItems] = useState(loadStoredItems);
  const [metric, setMetric] = useState('pct');
  const [includeCdi, setIncludeCdi] = useState(false);
  const [includeIbov, setIncludeIbov] = useState(false);
  const [simResult, setSimResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const skipNextFetchRef = useRef(false);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    } catch {
      // ignore quota errors
    }
  }, [items]);

  const executeSimulation = useCallback(
    async (nextItems, cdiFlag, ibovFlag) => {
      if (!nextItems.length) {
        setSimResult(null);
        return true;
      }
      setLoading(true);
      try {
        const res = await api.runSimulation({
          items: nextItems,
          include_cdi: cdiFlag,
          include_ibov: ibovFlag,
        });
        setSimResult(res);
        return true;
      } catch (err) {
        notify?.(err.message, 'error');
        return false;
      } finally {
        setLoading(false);
      }
    },
    [notify]
  );

  useEffect(() => {
    if (skipNextFetchRef.current) {
      skipNextFetchRef.current = false;
      return;
    }
    if (items.length > 0) {
      executeSimulation(items, includeCdi, includeIbov);
    } else {
      setSimResult(null);
    }
  }, [items, includeCdi, includeIbov, executeSimulation]);

  const handleAddItem = async (newItem) => {
    if (items.length >= 15) {
      notify?.('Limite máximo de 15 ativos simultâneos no simulador', 'error');
      return false;
    }
    const nextItems = [...items, newItem];
    const ok = await executeSimulation(nextItems, includeCdi, includeIbov);
    if (ok) {
      skipNextFetchRef.current = true;
      setItems(nextItems);
      notify?.('Ativo adicionado à simulação!', 'success');
    }
    return ok;
  };

  const handleRemoveItem = (itemId) => {
    setItems((prev) => prev.filter((entry) => entry.id !== itemId));
  };

  const handleClearAll = () => {
    setItems([]);
    setSimResult(null);
  };

  const chartData = useMemo(
    () => buildMergedChartData(simResult, metric, includeCdi, includeIbov),
    [simResult, metric, includeCdi, includeIbov]
  );

  const resultItems = simResult?.items || [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button
          type="button"
          className={`btn ${subTab === 'assets' ? 'btn-primary' : ''}`}
          onClick={() => setSubTab('assets')}
        >
          <FlaskConical size={15} />
          <span>Comparar Ativos</span>
        </button>
        <button
          type="button"
          className={`btn ${subTab === 'portfolio' ? 'btn-primary' : ''}`}
          onClick={() => setSubTab('portfolio')}
        >
          <Briefcase size={15} />
          <span>Simular Carteira</span>
        </button>
      </div>

      {subTab === 'portfolio' ? (
        <PortfolioSimulatorView hideValues={hideValues} notify={notify} />
      ) : (
        <>
          <div className="card">
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'flex-start',
                flexWrap: 'wrap',
                gap: 12,
                marginBottom: 16,
              }}
            >
              <div>
                <div className="card-title">Simulador de Rentabilidade</div>
                <div className="text-muted" style={{ fontSize: '0.84rem', marginTop: 4 }}>
                  Curva histórica de retorno total (com desdobramentos e proventos ajustados)
                </div>
              </div>

              <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
                <div style={{ display: 'flex', gap: 4 }}>
                  <button
                    type="button"
                    className={`btn btn-sm ${metric === 'pct' ? 'btn-primary' : ''}`}
                    onClick={() => setMetric('pct')}
                  >
                    Rentabilidade (%)
                  </button>
                  <button
                    type="button"
                    className={`btn btn-sm ${metric === 'value' ? 'btn-primary' : ''}`}
                    onClick={() => setMetric('value')}
                  >
                    Valor (R$)
                  </button>
                </div>

                <button
                  type="button"
                  className={`btn btn-sm ${includeCdi ? 'btn-primary' : ''}`}
                  onClick={() => setIncludeCdi((v) => !v)}
                  title="Exibir linha de referência 100% CDI"
                >
                  CDI
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${includeIbov ? 'btn-primary' : ''}`}
                  onClick={() => setIncludeIbov((v) => !v)}
                  title="Exibir linha de referência Ibovespa"
                >
                  Ibovespa
                </button>

                {items.length > 0 && (
                  <>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => executeSimulation(items, includeCdi, includeIbov)}
                      disabled={loading}
                      title="Recalcular curvas"
                    >
                      <RefreshCw size={14} className={loading ? 'spin' : ''} />
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={handleClearAll}
                      title="Limpar todos os ativos simulados"
                    >
                      <Trash2 size={14} />
                      <span>Limpar</span>
                    </button>
                  </>
                )}
              </div>
            </div>

            {simResult?.warnings?.length > 0 && (
              <div className="ww-warning-banner" style={{ marginBottom: 14 }}>
                <div>
                  <strong>Aviso:</strong> {simResult.warnings.join(' · ')}
                </div>
              </div>
            )}

            <SimulatorAssetChart
              chartData={chartData}
              resultItems={resultItems}
              metric={metric}
              includeCdi={includeCdi}
              includeIbov={includeIbov}
              loading={loading}
              hideValues={hideValues}
            />

            {resultItems.length > 0 && (
              <SimulatorComparisonTable
                resultItems={resultItems}
                hideValues={hideValues}
                onRemove={handleRemoveItem}
              />
            )}
          </div>

          <SimulatorForm onAddItem={handleAddItem} loading={loading} notify={notify} />
        </>
      )}
    </div>
  );
}
