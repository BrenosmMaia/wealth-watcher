import { Copy, FlaskConical, Play, Plus, RefreshCw, Scale, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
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
import DatePicker from './DatePicker';

const STORAGE_KEY = 'ww_portfolio_simulator_v1';

const ASSET_KINDS = [
  'Ação',
  'BDR',
  'FII',
  'ETF',
  'Criptomoeda',
  'Moeda',
  'Renda Fixa',
  'Tesouro Direto',
];
const MARKET_KINDS = new Set(['Ação', 'BDR', 'FII', 'ETF', 'Criptomoeda']);
const FIXED_INSTRUMENTS = ['CDB', 'RDB', 'LCI', 'LCA', 'CRI', 'CRA', 'Debênture'];
const FIXED_INDEXERS = [
  { id: 'CDI', label: '% CDI' },
  { id: 'PRE', label: 'Pré % a.a.' },
  { id: 'IPCA', label: 'IPCA+ %' },
];
const TREASURY_BONDS = ['Tesouro Selic', 'Tesouro Prefixado', 'Tesouro IPCA+'];
const CURRENCIES = ['USD', 'EUR', 'GBP', 'JPY', 'CHF', 'CAD'];

function getDefaultDateIso() {
  const dt = new Date();
  dt.setFullYear(dt.getFullYear() - 1);
  return dt.toISOString().slice(0, 10);
}

function makeId(prefix) {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
}

function createDefaultSimplifiedAllocations() {
  return [
    {
      id: makeId('al'),
      asset_kind: 'Renda Fixa',
      symbol: '',
      currency_code: '',
      fixed_instrument: 'CDB',
      fixed_indexer: 'CDI',
      fixed_rate: '100',
      treasury_bond: '',
      label: '',
      weight_pct: '50',
    },
    {
      id: makeId('al'),
      asset_kind: 'ETF',
      symbol: 'IVVB11',
      currency_code: '',
      fixed_instrument: 'CDB',
      fixed_indexer: 'CDI',
      fixed_rate: '100',
      treasury_bond: 'Tesouro Selic',
      label: '',
      weight_pct: '50',
    },
  ];
}

function createDefaultCompleteRows() {
  const startIso = getDefaultDateIso();
  return [
    {
      id: makeId('tx'),
      date: startIso,
      operation: 'Compra',
      asset_kind: 'Renda Fixa',
      symbol: '',
      currency_code: 'USD',
      fixed_instrument: 'CDB',
      fixed_indexer: 'CDI',
      fixed_rate: '110',
      treasury_bond: 'Tesouro Selic',
      label: '',
      amount: '5000',
    },
    {
      id: makeId('tx'),
      date: startIso,
      operation: 'Compra',
      asset_kind: 'Ação',
      symbol: 'PETR4',
      currency_code: 'USD',
      fixed_instrument: 'CDB',
      fixed_indexer: 'CDI',
      fixed_rate: '100',
      treasury_bond: 'Tesouro Selic',
      label: '',
      amount: '5000',
    },
  ];
}

function loadStoredState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch {
    return null;
  }
}

function parseNum(raw) {
  const n = Number(String(raw ?? '').replace(',', '.'));
  return Number.isFinite(n) ? n : Number.NaN;
}

function buildPortfolioChartData(result, metric, includeCdi, includeIbov) {
  if (!result?.points?.length) return [];
  const byDate = new Map();
  const ensure = (d) => {
    if (!byDate.has(d)) byDate.set(d, { date: d });
    return byDate.get(d);
  };

  for (const pt of result.points) {
    const row = ensure(pt.date);
    row.portfolio = metric === 'value' ? pt.value : pt.return_pct;
    if (metric === 'value') {
      row.invested = pt.invested;
    }
  }

  const addBench = (key, enabled) => {
    if (!enabled) return;
    for (const pt of result.benchmarks?.[key] || []) {
      const row = ensure(pt.date);
      row[`bench_${key}`] = metric === 'value' ? pt.value : pt.return_pct;
    }
  };
  addBench('cdi', includeCdi);
  addBench('ibov', includeIbov);

  return Array.from(byDate.values()).sort((a, b) => a.date.localeCompare(b.date));
}

function PortfolioTooltip({ active, payload, label, metric, hideValues }) {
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

function AssetSpecInputs({ row, onChange }) {
  const kind = row.asset_kind;
  if (MARKET_KINDS.has(kind)) {
    return (
      <input
        className="input mono"
        value={row.symbol}
        onChange={(e) => onChange({ symbol: e.target.value.toUpperCase() })}
        placeholder={
          kind === 'Criptomoeda' ? 'Ex: BTC' : kind === 'FII' ? 'Ex: HGLG11' : 'Ex: PETR4'
        }
        aria-label="Ticker do ativo"
        style={{ minWidth: 110 }}
      />
    );
  }
  if (kind === 'Moeda') {
    return (
      <select
        className="select mono"
        value={row.currency_code || 'USD'}
        onChange={(e) => onChange({ currency_code: e.target.value })}
        aria-label="Moeda"
      >
        {CURRENCIES.map((code) => (
          <option key={code} value={code}>
            {code}
          </option>
        ))}
      </select>
    );
  }
  if (kind === 'Renda Fixa') {
    return (
      <div style={{ display: 'flex', gap: 6, flexWrap: 'nowrap' }}>
        <select
          className="select"
          value={row.fixed_instrument || 'CDB'}
          onChange={(e) => onChange({ fixed_instrument: e.target.value })}
          aria-label="Título de Renda Fixa"
          style={{ width: 92 }}
        >
          {FIXED_INSTRUMENTS.map((inst) => (
            <option key={inst} value={inst}>
              {inst}
            </option>
          ))}
        </select>
        <select
          className="select"
          value={row.fixed_indexer || 'CDI'}
          onChange={(e) => onChange({ fixed_indexer: e.target.value })}
          aria-label="Indexador"
          style={{ width: 102 }}
        >
          {FIXED_INDEXERS.map((idx) => (
            <option key={idx.id} value={idx.id}>
              {idx.label}
            </option>
          ))}
        </select>
        <input
          type="number"
          step="any"
          min="0.01"
          className="input mono"
          value={row.fixed_rate}
          onChange={(e) => onChange({ fixed_rate: e.target.value })}
          placeholder="100"
          aria-label="Taxa de Renda Fixa"
          style={{ width: 78 }}
        />
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', gap: 6, flexWrap: 'nowrap' }}>
      <select
        className="select"
        value={row.treasury_bond || 'Tesouro Selic'}
        onChange={(e) => onChange({ treasury_bond: e.target.value })}
        aria-label="Título do Tesouro Direto"
        style={{ minWidth: 145 }}
      >
        {TREASURY_BONDS.map((b) => (
          <option key={b} value={b}>
            {b}
          </option>
        ))}
      </select>
      {row.treasury_bond !== 'Tesouro Selic' && (
        <input
          type="number"
          step="any"
          min="0.01"
          className="input mono"
          value={row.fixed_rate}
          onChange={(e) => onChange({ fixed_rate: e.target.value })}
          placeholder="6.5"
          aria-label="Taxa anual do Tesouro"
          style={{ width: 78 }}
        />
      )}
    </div>
  );
}

function SimplifiedEditor({
  startDate,
  setStartDate,
  initialAmount,
  setInitialAmount,
  monthlyContribution,
  setMonthlyContribution,
  allocations,
  setAllocations,
  todayIso,
  loading,
  onSimulate,
}) {
  const totalWeight = useMemo(
    () =>
      allocations.reduce((acc, row) => {
        const w = parseNum(row.weight_pct);
        return acc + (Number.isFinite(w) && w > 0 ? w : 0);
      }, 0),
    [allocations]
  );
  const weightOk = Math.abs(totalWeight - 100) <= 0.15;

  const updateRow = (id, patch) => {
    setAllocations((prev) => prev.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  };

  const addRow = () => {
    const remaining = Math.max(0, Number((100 - totalWeight).toFixed(2)));
    setAllocations((prev) => [
      ...prev,
      {
        id: makeId('al'),
        asset_kind: 'Ação',
        symbol: '',
        currency_code: 'USD',
        fixed_instrument: 'CDB',
        fixed_indexer: 'CDI',
        fixed_rate: '100',
        treasury_bond: 'Tesouro Selic',
        label: '',
        weight_pct: remaining > 0 ? String(remaining) : '10',
      },
    ]);
  };

  const distributeEqually = () => {
    if (!allocations.length) return;
    const each = Number((100 / allocations.length).toFixed(2));
    setAllocations((prev) =>
      prev.map((row, idx) => {
        const val =
          idx === prev.length - 1 ? Number((100 - each * (prev.length - 1)).toFixed(2)) : each;
        return { ...row, weight_pct: String(val) };
      })
    );
  };

  return (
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
          <div className="card-title">Alocação da Carteira — Modo Simplificado (%)</div>
          <div className="text-muted" style={{ fontSize: '0.84rem', marginTop: 4 }}>
            Defina a data inicial, o aporte e o percentual de cada ativo (Buy &amp; Hold
            proporcional).
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span className={`pill ${weightOk ? 'pill-pos' : 'pill-neg'}`}>
            Total: {totalWeight.toFixed(1)}% / 100%
          </span>
          <button
            type="button"
            className="btn btn-sm"
            onClick={distributeEqually}
            disabled={!allocations.length}
            title="Distribuir 100% igualmente entre os ativos"
          >
            <Scale size={14} />
            <span>Distribuir igualmente</span>
          </button>
        </div>
      </div>

      <div className="form-grid" style={{ marginBottom: 16 }}>
        <div className="form-field">
          <label htmlFor="port-sim-start">Data Inicial</label>
          <DatePicker
            id="port-sim-start"
            value={startDate}
            min="1995-01-01"
            max={todayIso}
            onChange={setStartDate}
          />
        </div>
        <div className="form-field">
          <label htmlFor="port-sim-initial">Aporte Inicial (R$)</label>
          <input
            id="port-sim-initial"
            type="number"
            step="any"
            min="1"
            className="input mono"
            value={initialAmount}
            onChange={(e) => setInitialAmount(e.target.value)}
          />
        </div>
        <div className="form-field">
          <label htmlFor="port-sim-monthly">Aporte Mensal — DCA (R$, opcional)</label>
          <input
            id="port-sim-monthly"
            type="number"
            step="any"
            min="0"
            className="input mono"
            value={monthlyContribution}
            onChange={(e) => setMonthlyContribution(e.target.value)}
            placeholder="0 (aporte único)"
          />
        </div>
      </div>

      <div
        style={{
          height: 6,
          borderRadius: 999,
          background: 'var(--bg-surface-elevated)',
          overflow: 'hidden',
          marginBottom: 14,
        }}
      >
        <div
          style={{
            height: '100%',
            width: `${Math.min(100, totalWeight)}%`,
            background: weightOk
              ? 'var(--positive)'
              : totalWeight > 100
                ? 'var(--danger)'
                : 'var(--accent)',
            transition: 'width 0.2s ease',
          }}
        />
      </div>

      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Tipo</th>
              <th>Ativo / Taxa</th>
              <th style={{ width: 120 }}>Peso (%)</th>
              <th style={{ width: 52 }} />
            </tr>
          </thead>
          <tbody>
            {allocations.map((row) => (
              <tr key={row.id}>
                <td>
                  <select
                    className="select"
                    value={row.asset_kind}
                    onChange={(e) => updateRow(row.id, { asset_kind: e.target.value })}
                    aria-label="Tipo de ativo"
                  >
                    {ASSET_KINDS.map((k) => (
                      <option key={k} value={k}>
                        {k}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <AssetSpecInputs row={row} onChange={(patch) => updateRow(row.id, patch)} />
                </td>
                <td>
                  <input
                    type="number"
                    step="any"
                    min="0.1"
                    max="100"
                    className="input mono"
                    value={row.weight_pct}
                    onChange={(e) => updateRow(row.id, { weight_pct: e.target.value })}
                    aria-label="Peso percentual"
                  />
                </td>
                <td style={{ textAlign: 'right' }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setAllocations((prev) => prev.filter((r) => r.id !== row.id))}
                    disabled={allocations.length <= 1}
                    title="Remover ativo"
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 10,
          marginTop: 14,
        }}
      >
        <button type="button" className="btn btn-sm" onClick={addRow}>
          <Plus size={14} />
          <span>Adicionar ativo</span>
        </button>
        <button
          type="button"
          className="btn btn-primary"
          onClick={onSimulate}
          disabled={loading || !weightOk}
        >
          <Play size={15} />
          <span>{loading ? 'Simulando carteira...' : 'Simular Carteira'}</span>
        </button>
      </div>
    </div>
  );
}

function CompleteSpreadsheetEditor({ rows, setRows, todayIso, loading, onSimulate }) {
  const updateRow = (id, patch) => {
    setRows((prev) => prev.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  };

  const addRow = () => {
    const lastDate = rows[rows.length - 1]?.date || getDefaultDateIso();
    setRows((prev) => [
      ...prev,
      {
        id: makeId('tx'),
        date: lastDate,
        operation: 'Compra',
        asset_kind: 'Ação',
        symbol: '',
        currency_code: 'USD',
        fixed_instrument: 'CDB',
        fixed_indexer: 'CDI',
        fixed_rate: '100',
        treasury_bond: 'Tesouro Selic',
        label: '',
        amount: '1000',
      },
    ]);
  };

  const duplicateRow = (row) => {
    setRows((prev) => [...prev, { ...row, id: makeId('tx') }]);
  };

  return (
    <div className="card">
      <div style={{ marginBottom: 14 }}>
        <div className="card-title">Planilha de Movimentações — Modo Completo (R$)</div>
        <div className="text-muted" style={{ fontSize: '0.84rem', marginTop: 4 }}>
          Preencha compras e vendas em datas e valores diferentes. A quantidade é calculada
          automaticamente pelo preço histórico de cada data.
        </div>
      </div>

      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th style={{ width: 142 }}>Data</th>
              <th style={{ width: 140 }}>Tipo</th>
              <th>Ativo / Taxa</th>
              <th style={{ width: 112 }}>Operação</th>
              <th style={{ width: 126 }}>Valor (R$)</th>
              <th style={{ width: 88, textAlign: 'right' }}>Ações</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <DatePicker
                    value={row.date}
                    min="1995-01-01"
                    max={todayIso}
                    onChange={(next) => updateRow(row.id, { date: next })}
                    ariaLabel="Data da operação"
                  />
                </td>
                <td>
                  <select
                    className="select"
                    value={row.asset_kind}
                    onChange={(e) => updateRow(row.id, { asset_kind: e.target.value })}
                    aria-label="Tipo de ativo"
                  >
                    {ASSET_KINDS.map((k) => (
                      <option key={k} value={k}>
                        {k}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <AssetSpecInputs row={row} onChange={(patch) => updateRow(row.id, patch)} />
                </td>
                <td>
                  <select
                    className="select"
                    value={row.operation}
                    onChange={(e) => updateRow(row.id, { operation: e.target.value })}
                    aria-label="Operação"
                  >
                    <option value="Compra">Compra</option>
                    <option value="Venda">Venda</option>
                  </select>
                </td>
                <td>
                  <input
                    type="number"
                    step="any"
                    min="0.01"
                    className="input mono"
                    value={row.amount}
                    onChange={(e) => updateRow(row.id, { amount: e.target.value })}
                    aria-label="Valor em reais"
                  />
                </td>
                <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                  <div style={{ display: 'inline-flex', gap: 4 }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => duplicateRow(row)}
                      title="Duplicar linha"
                    >
                      <Copy size={13} />
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => setRows((prev) => prev.filter((r) => r.id !== row.id))}
                      disabled={rows.length <= 1}
                      title="Remover linha"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 10,
          marginTop: 14,
        }}
      >
        <button type="button" className="btn btn-sm" onClick={addRow}>
          <Plus size={14} />
          <span>Adicionar linha</span>
        </button>
        <button
          type="button"
          className="btn btn-primary"
          onClick={onSimulate}
          disabled={loading || !rows.length}
        >
          <Play size={15} />
          <span>{loading ? 'Simulando carteira...' : 'Simular Carteira'}</span>
        </button>
      </div>
    </div>
  );
}

function serializeAssetFields(row) {
  const kind = row.asset_kind;
  const isFixed = kind === 'Renda Fixa';
  const isTreasury = kind === 'Tesouro Direto';
  const parsedRate = parseNum(row.fixed_rate);
  return {
    asset_kind: kind,
    symbol: MARKET_KINDS.has(kind)
      ? String(row.symbol || '')
          .trim()
          .toUpperCase()
      : '',
    currency_code: kind === 'Moeda' ? String(row.currency_code || 'USD').toUpperCase() : '',
    fixed_instrument: isFixed ? row.fixed_instrument || 'CDB' : '',
    fixed_indexer: isFixed ? row.fixed_indexer || 'CDI' : '',
    fixed_rate:
      isFixed || (isTreasury && row.treasury_bond !== 'Tesouro Selic')
        ? Number.isFinite(parsedRate)
          ? parsedRate
          : null
        : null,
    treasury_bond: isTreasury ? row.treasury_bond || 'Tesouro Selic' : '',
    label: String(row.label || '').trim(),
  };
}

function buildPortfolioPayload({
  mode,
  startDate,
  initialAmount,
  monthlyContribution,
  allocations,
  completeRows,
  includeCdi,
  includeIbov,
}) {
  if (mode === 'simplified') {
    const initAmt = parseNum(initialAmount);
    const monthlyAmt = parseNum(monthlyContribution || '0');
    if (!Number.isFinite(initAmt) || initAmt <= 0) {
      return { error: 'Informe um aporte inicial maior que zero' };
    }
    if (!Number.isFinite(monthlyAmt) || monthlyAmt < 0) {
      return { error: 'Aporte mensal deve ser zero ou maior' };
    }
    return {
      payload: {
        mode: 'simplified',
        start_date: startDate,
        initial_amount: initAmt,
        monthly_contribution: monthlyAmt,
        allocations: allocations.map((row) => ({
          id: row.id,
          weight_pct: parseNum(row.weight_pct) || 0,
          ...serializeAssetFields(row),
        })),
        include_cdi: includeCdi,
        include_ibov: includeIbov,
      },
    };
  }
  return {
    payload: {
      mode: 'complete',
      transactions: completeRows.map((row) => ({
        id: row.id,
        date: row.date,
        operation: row.operation || 'Compra',
        amount: parseNum(row.amount) || 0,
        ...serializeAssetFields(row),
      })),
      include_cdi: includeCdi,
      include_ibov: includeIbov,
    },
  };
}

function PortfolioResultPanel({
  result,
  chartData,
  metric,
  setMetric,
  includeCdi,
  includeIbov,
  onToggleBench,
  onRefresh,
  loading,
  hideValues,
}) {
  const summary = result?.summary;
  const isPos = (summary?.profit_loss ?? 0) >= 0;

  return (
    <>
      {summary && (
        <div className="kpi-grid">
          <div className="kpi-card">
            <div className="kpi-label">Total Aportado</div>
            <div className="kpi-value mono">{formatBRL(summary.total_invested, hideValues)}</div>
            <div className="kpi-sub">Desde {formatDateBR(summary.start_date)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Patrimônio Final</div>
            <div className="kpi-value mono">{formatBRL(summary.final_value, hideValues)}</div>
            <div className="kpi-sub">Em {formatDateBR(summary.end_date)}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Lucro / Prejuízo</div>
            <div
              className="kpi-value mono"
              style={{ color: isPos ? 'var(--positive)' : 'var(--negative)' }}
            >
              {summary.profit_loss >= 0 ? '+' : ''}
              {formatBRL(summary.profit_loss, hideValues)}
            </div>
            <div className="kpi-sub">Resultado consolidado</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Rentabilidade Total</div>
            <div
              className="kpi-value mono"
              style={{ color: isPos ? 'var(--positive)' : 'var(--negative)' }}
            >
              {formatPct(summary.return_pct, true)}
            </div>
            <div className="kpi-sub">Sobre o total aportado</div>
          </div>
        </div>
      )}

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
            <div className="card-title">Evolução da Carteira Simulada</div>
            <div className="text-muted" style={{ fontSize: '0.84rem', marginTop: 4 }}>
              Curva consolidada da carteira comparada aos benchmarks com o mesmo fluxo de aportes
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
                Patrimônio (R$)
              </button>
            </div>
            <button
              type="button"
              className={`btn btn-sm ${includeCdi ? 'btn-primary' : ''}`}
              onClick={() => onToggleBench('cdi')}
            >
              CDI
            </button>
            <button
              type="button"
              className={`btn btn-sm ${includeIbov ? 'btn-primary' : ''}`}
              onClick={() => onToggleBench('ibov')}
            >
              Ibovespa
            </button>
            {result && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={onRefresh}
                disabled={loading}
                title="Recalcular carteira"
              >
                <RefreshCw size={14} className={loading ? 'spin' : ''} />
              </button>
            )}
          </div>
        </div>

        {result?.warnings?.length > 0 && (
          <div className="ww-warning-banner" style={{ marginBottom: 14 }}>
            <div>
              <strong>Aviso:</strong> {result.warnings.join(' · ')}
            </div>
          </div>
        )}

        {chartData.length === 0 ? (
          <div
            style={{
              textAlign: 'center',
              padding: '48px 20px',
              border: '1px dashed var(--border-strong)',
              borderRadius: 12,
              color: 'var(--text-muted)',
            }}
          >
            <FlaskConical size={28} style={{ opacity: 0.65, marginBottom: 10 }} />
            <div style={{ fontWeight: 600, color: 'var(--text-primary)', marginBottom: 4 }}>
              {loading ? 'Calculando histórico da carteira...' : 'Monte sua carteira abaixo'}
            </div>
            <div style={{ fontSize: '0.85rem' }}>
              Configure os ativos e clique em <strong>Simular Carteira</strong> para visualizar a
              evolução consolidada.
            </div>
          </div>
        ) : (
          <div style={{ width: '100%', height: 340 }}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 10, right: 16, left: 6, bottom: 4 }}>
                <CartesianGrid
                  strokeDasharray="3 3"
                  stroke="var(--border-subtle)"
                  vertical={false}
                />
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
                  width={metric === 'value' ? 88 : 52}
                />
                {metric === 'pct' && (
                  <ReferenceLine y={0} stroke="var(--border-strong)" strokeDasharray="3 3" />
                )}
                <Tooltip content={<PortfolioTooltip metric={metric} hideValues={hideValues} />} />
                <Line
                  type="monotone"
                  dataKey="portfolio"
                  name="Carteira Simulada"
                  stroke="#6366f1"
                  strokeWidth={2.6}
                  dot={false}
                  connectNulls
                />
                {metric === 'value' && (
                  <Line
                    type="monotone"
                    dataKey="invested"
                    name="Total Aportado"
                    stroke="#94a3b8"
                    strokeWidth={1.6}
                    strokeDasharray="4 4"
                    dot={false}
                    connectNulls
                  />
                )}
                {includeCdi && (
                  <Line
                    type="monotone"
                    dataKey="bench_cdi"
                    name="CDI"
                    stroke="#64748b"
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
                    name="Ibovespa"
                    stroke="#0ea5e9"
                    strokeWidth={1.8}
                    strokeDasharray="5 4"
                    dot={false}
                    connectNulls
                  />
                )}
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}

        {result?.assets?.length > 0 && (
          <div className="table-wrap" style={{ marginTop: 18 }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Ativo</th>
                  <th>Tipo</th>
                  <th style={{ textAlign: 'right' }}>Peso Final</th>
                  <th style={{ textAlign: 'right' }}>Aportado</th>
                  <th style={{ textAlign: 'right' }}>Valor Final</th>
                  <th style={{ textAlign: 'right' }}>Resultado</th>
                  <th style={{ textAlign: 'right' }}>Rentabilidade</th>
                </tr>
              </thead>
              <tbody>
                {result.assets.map((asset) => {
                  const pos = asset.profit_loss >= 0;
                  return (
                    <tr key={asset.id}>
                      <td className="mono" style={{ fontWeight: 600 }}>
                        {asset.label}
                      </td>
                      <td>{asset.asset_kind}</td>
                      <td className="mono" style={{ textAlign: 'right' }}>
                        {asset.weight_pct.toFixed(1)}%
                      </td>
                      <td className="mono" style={{ textAlign: 'right' }}>
                        {formatBRL(asset.invested, hideValues)}
                      </td>
                      <td className="mono" style={{ textAlign: 'right', fontWeight: 600 }}>
                        {formatBRL(asset.final_value, hideValues)}
                      </td>
                      <td
                        className="mono"
                        style={{
                          textAlign: 'right',
                          color: pos ? 'var(--positive)' : 'var(--negative)',
                        }}
                      >
                        {asset.profit_loss >= 0 ? '+' : ''}
                        {formatBRL(asset.profit_loss, hideValues)}
                      </td>
                      <td style={{ textAlign: 'right' }}>
                        <span className={`pill ${pos ? 'pill-pos' : 'pill-neg'}`}>
                          {formatPct(asset.return_pct, true)}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}

export default function PortfolioSimulatorView({ hideValues, notify }) {
  const stored = useMemo(() => loadStoredState(), []);
  const todayIso = new Date().toISOString().slice(0, 10);

  const [mode, setMode] = useState(stored?.mode || 'simplified');
  const [startDate, setStartDate] = useState(stored?.startDate || getDefaultDateIso());
  const [initialAmount, setInitialAmount] = useState(stored?.initialAmount || '10000');
  const [monthlyContribution, setMonthlyContribution] = useState(
    stored?.monthlyContribution || '0'
  );
  const [allocations, setAllocations] = useState(
    stored?.allocations?.length ? stored.allocations : createDefaultSimplifiedAllocations
  );
  const [completeRows, setCompleteRows] = useState(
    stored?.completeRows?.length ? stored.completeRows : createDefaultCompleteRows
  );

  const [metric, setMetric] = useState('pct');
  const [includeCdi, setIncludeCdi] = useState(true);
  const [includeIbov, setIncludeIbov] = useState(false);
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          mode,
          startDate,
          initialAmount,
          monthlyContribution,
          allocations,
          completeRows,
        })
      );
    } catch {
      // ignore quota errors
    }
  }, [mode, startDate, initialAmount, monthlyContribution, allocations, completeRows]);

  const runSimulation = useCallback(
    async (overrideCdi = includeCdi, overrideIbov = includeIbov) => {
      const { payload, error } = buildPortfolioPayload({
        mode,
        startDate,
        initialAmount,
        monthlyContribution,
        allocations,
        completeRows,
        includeCdi: overrideCdi,
        includeIbov: overrideIbov,
      });
      if (error) {
        notify?.(error, 'error');
        return;
      }

      setLoading(true);
      try {
        const res = await api.runPortfolioSimulation(payload);
        setResult(res);
      } catch (err) {
        notify?.(err.message, 'error');
      } finally {
        setLoading(false);
      }
    },
    [
      mode,
      startDate,
      initialAmount,
      monthlyContribution,
      allocations,
      completeRows,
      includeCdi,
      includeIbov,
      notify,
    ]
  );

  const handleToggleBench = (which) => {
    const nextCdi = which === 'cdi' ? !includeCdi : includeCdi;
    const nextIbov = which === 'ibov' ? !includeIbov : includeIbov;
    setIncludeCdi(nextCdi);
    setIncludeIbov(nextIbov);
    if (result) {
      runSimulation(nextCdi, nextIbov);
    }
  };

  const chartData = useMemo(
    () => buildPortfolioChartData(result, metric, includeCdi, includeIbov),
    [result, metric, includeCdi, includeIbov]
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 10,
        }}
      >
        <div style={{ display: 'flex', gap: 6 }}>
          <button
            type="button"
            className={`btn btn-sm ${mode === 'simplified' ? 'btn-primary' : ''}`}
            onClick={() => {
              setMode('simplified');
              setResult(null);
            }}
          >
            Simplificada (Alocação %)
          </button>
          <button
            type="button"
            className={`btn btn-sm ${mode === 'complete' ? 'btn-primary' : ''}`}
            onClick={() => {
              setMode('complete');
              setResult(null);
            }}
          >
            Completa (Planilha R$)
          </button>
        </div>
      </div>

      <PortfolioResultPanel
        result={result}
        chartData={chartData}
        metric={metric}
        setMetric={setMetric}
        includeCdi={includeCdi}
        includeIbov={includeIbov}
        onToggleBench={handleToggleBench}
        onRefresh={() => runSimulation()}
        loading={loading}
        hideValues={hideValues}
      />

      {mode === 'simplified' ? (
        <SimplifiedEditor
          startDate={startDate}
          setStartDate={setStartDate}
          initialAmount={initialAmount}
          setInitialAmount={setInitialAmount}
          monthlyContribution={monthlyContribution}
          setMonthlyContribution={setMonthlyContribution}
          allocations={allocations}
          setAllocations={setAllocations}
          todayIso={todayIso}
          loading={loading}
          onSimulate={() => runSimulation()}
        />
      ) : (
        <CompleteSpreadsheetEditor
          rows={completeRows}
          setRows={setCompleteRows}
          todayIso={todayIso}
          loading={loading}
          onSimulate={() => runSimulation()}
        />
      )}
    </div>
  );
}
