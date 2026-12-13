import { Calculator, Save, Sparkles } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import { formatBRL, formatPct } from '../utils/format';
import { clearTabCachePrefix, getTabCache, setTabCache } from '../utils/tabCache';
import { PageSkeleton } from './Skeleton';

const DEPOSIT_PRESETS = [1000, 2500, 5000, 10000, 20000];

export default function RebalanceView({ hideValues, refreshKey, notify }) {
  const [deposit, setDeposit] = useState(5000);
  const initialCache = getTabCache(`rebalance:${refreshKey}:5000`);
  const [data, setData] = useState(() => initialCache || null);
  const [draftTargets, setDraftTargets] = useState(() => {
    const map = {};
    (initialCache?.items || []).forEach((item) => {
      map[item.asset_type] = item.target_pct;
    });
    return map;
  });
  const [saving, setSaving] = useState(false);

  const load = useCallback(
    async (amount, { bypassCache = false } = {}) => {
      const normalized = Number(amount) || 0;
      const cacheKey = `rebalance:${refreshKey}:${normalized}`;
      if (!bypassCache) {
        const cached = getTabCache(cacheKey);
        if (cached) {
          setData(cached);
          const map = {};
          (cached.items || []).forEach((item) => {
            map[item.asset_type] = item.target_pct;
          });
          setDraftTargets(map);
          return;
        }
      }
      try {
        const res = await api.getRebalance(normalized);
        setTabCache(cacheKey, res);
        setData(res);
        const map = {};
        (res.items || []).forEach((item) => {
          map[item.asset_type] = item.target_pct;
        });
        setDraftTargets(map);
      } catch (err) {
        notify(err.message, 'error');
      }
    },
    [notify, refreshKey]
  );

  useEffect(() => {
    const cacheKey = `rebalance:${refreshKey}:${Number(deposit) || 0}`;
    if (getTabCache(cacheKey)) {
      load(deposit);
      return undefined;
    }
    const t = setTimeout(() => load(deposit), 180);
    return () => clearTimeout(t);
  }, [deposit, load, refreshKey]);

  const draftSum = useMemo(
    () => Object.values(draftTargets).reduce((acc, v) => acc + (Number(v) || 0), 0),
    [draftTargets]
  );

  const handleTargetChange = (assetType, value) => {
    const num = Math.max(0, Math.min(100, Number(value) || 0));
    setDraftTargets((prev) => ({ ...prev, [assetType]: num }));
  };

  const handleSaveTargets = async () => {
    if (Math.abs(draftSum - 100) > 0.1) {
      notify(`A soma das metas precisa fechar em 100% (atual: ${draftSum.toFixed(1)}%)`, 'error');
      return;
    }
    setSaving(true);
    try {
      const targets = Object.entries(draftTargets).map(([asset_type, target_pct]) => ({
        asset_type,
        target_pct: Number(target_pct) || 0,
      }));
      await api.saveRebalanceTargets(targets);
      clearTabCachePrefix('rebalance:');
      await load(deposit, { bypassCache: true });
      notify('Metas de alocação salvas!', 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSaving(false);
    }
  };

  if (!data) {
    return <PageSkeleton variant="dashboard" />;
  }

  const chartData = data.items.map((item) => ({
    name: item.asset_type.replace('Renda Fixa ', 'RF '),
    Atual: item.current_pct,
    Meta: item.target_pct,
    'Pós-Aporte': item.projected_pct,
  }));

  const isSumValid = Math.abs(draftSum - 100) <= 0.1;

  return (
    <>
      {/* Smart Deposit Simulator */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Sparkles size={17} color="var(--accent)" />
                Simulador de Aporte Inteligente
              </div>
              <div className="card-subtitle">
                Distribui o novo aporte apenas nas classes abaixo da meta, sem precisar vender nada
              </div>
            </div>
            <Calculator size={18} color="var(--text-muted)" />
          </div>

          <div className="form-field">
            <label htmlFor="rebalance-deposit">Quanto você pretende aportar agora? (R$)</label>
            <input
              id="rebalance-deposit"
              type="number"
              min="0"
              step="100"
              className="input mono"
              style={{ fontSize: 18, fontWeight: 700, padding: '12px 14px' }}
              value={deposit}
              onChange={(e) => setDeposit(e.target.value)}
            />
          </div>

          <div className="preset-row">
            {DEPOSIT_PRESETS.map((val) => (
              <button
                key={val}
                type="button"
                className={`btn btn-sm ${Number(deposit) === val ? 'btn-primary' : ''}`}
                onClick={() => setDeposit(val)}
              >
                + {formatBRL(val, false)}
              </button>
            ))}
          </div>

          <div
            style={{
              marginTop: 18,
              paddingTop: 14,
              borderTop: '1px solid var(--border)',
              display: 'flex',
              justifyContent: 'space-between',
              fontSize: 13,
            }}
          >
            <span className="text-muted">Patrimônio projetado pós-aporte:</span>
            <strong className="mono" style={{ fontSize: 15 }}>
              {formatBRL(data.projected_total, hideValues)}
            </strong>
          </div>
        </div>

        {/* Comparison Chart */}
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Atual vs. Meta vs. Pós-Aporte (%)</div>
              <div className="card-subtitle">Convergência visual da carteira por classe</div>
            </div>
          </div>
          <div style={{ width: '100%', height: 225 }}>
            <ResponsiveContainer>
              <BarChart data={chartData} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                <CartesianGrid
                  strokeDasharray="3 3"
                  stroke="rgba(148,163,184,0.12)"
                  vertical={false}
                />
                <XAxis
                  dataKey="name"
                  tick={{ fill: '#94a3b8', fontSize: 10 }}
                  axisLine={false}
                  tickLine={false}
                  interval={0}
                  angle={-15}
                  textAnchor="end"
                  height={44}
                />
                <YAxis
                  tickFormatter={(v) => `${v}%`}
                  tick={{ fill: '#94a3b8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  formatter={(v) => `${Number(v).toFixed(1)}%`}
                  contentStyle={{
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border-strong)',
                    borderRadius: 10,
                    fontSize: 12,
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="Atual" fill="#6366f1" radius={[4, 4, 0, 0]} />
                <Bar dataKey="Meta" fill="#94a3b8" radius={[4, 4, 0, 0]} />
                <Bar dataKey="Pós-Aporte" fill="#10b981" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Allocation Targets & Action Table */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Plano de Aporte & Metas por Classe</div>
            <div className="card-subtitle">
              Ajuste o percentual alvo de cada classe e clique em salvar para recalcular
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span className={`badge ${isSumValid ? 'badge-pos' : 'badge-neg'}`}>
              Soma das metas: {draftSum.toFixed(1)}%
            </span>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={saving || !isSumValid}
              onClick={handleSaveTargets}
            >
              <Save size={14} /> {saving ? 'Salvando...' : 'Salvar Metas'}
            </button>
          </div>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Classe de Ativo</th>
                <th className="num">Saldo Atual</th>
                <th className="num">Atual %</th>
                <th className="num" style={{ width: 150 }}>
                  Meta %
                </th>
                <th className="num">Desvio</th>
                <th className="num">Aporte Sugerido</th>
                <th className="num">Pós-Aporte %</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => {
                const diff = item.diff_pct;
                return (
                  <tr key={item.asset_type}>
                    <td>
                      <div className="asset-cell">
                        <span className="asset-dot" style={{ background: item.color }} />
                        <span className="asset-name">{item.asset_type}</span>
                      </div>
                    </td>
                    <td className="num">{formatBRL(item.current_value, hideValues)}</td>
                    <td className="num">{formatPct(item.current_pct)}</td>
                    <td className="num">
                      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                        <input
                          type="number"
                          min="0"
                          max="100"
                          step="1"
                          className="input mono"
                          style={{ width: 72, textAlign: 'right', padding: '5px 8px' }}
                          value={draftTargets[item.asset_type] ?? item.target_pct}
                          onChange={(e) => handleTargetChange(item.asset_type, e.target.value)}
                        />
                        <span className="text-muted">%</span>
                      </div>
                    </td>
                    <td className="num">
                      <span
                        className={`badge ${
                          Math.abs(diff) < 1.5
                            ? 'badge-neutral'
                            : diff < 0
                              ? 'badge-neg'
                              : 'badge-pos'
                        }`}
                      >
                        {formatPct(diff, true)}
                      </span>
                    </td>
                    <td className="num">
                      {item.suggested_deposit > 0 ? (
                        <strong className="text-pos">
                          + {formatBRL(item.suggested_deposit, hideValues)}
                        </strong>
                      ) : (
                        <span className="text-muted">Aguardar</span>
                      )}
                    </td>
                    <td className="num">
                      <strong>{formatPct(item.projected_pct)}</strong>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
