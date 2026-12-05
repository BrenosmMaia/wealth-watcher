import { RotateCcw, Save, X } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import {
  formatBRL,
  formatDateBR,
  formatPct,
  formatQty,
  getOperationBadgeClass,
} from '../utils/format';

export default function AssetDetailDrawer({ product, hideValues, onClose, onRefresh, notify }) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [priceInput, setPriceInput] = useState('');
  const [saving, setSaving] = useState(false);

  const loadDetail = useCallback(async () => {
    if (!product) return;
    setLoading(true);
    try {
      const res = await api.getPositionDetail(product);
      setDetail(res);
      setPriceInput(String(Number(res.position.current_price || 0).toFixed(2)));
    } catch (err) {
      notify(err.message, 'error');
      onClose();
    } finally {
      setLoading(false);
    }
  }, [product, notify, onClose]);

  useEffect(() => {
    if (product) loadDetail();
  }, [product, loadDetail]);

  if (!product) return null;

  const handleSavePrice = async (e) => {
    e.preventDefault();
    const val = Number(String(priceInput).replace(',', '.'));
    if (!Number.isFinite(val) || val <= 0) {
      notify('Informe um preço válido', 'error');
      return;
    }
    setSaving(true);
    try {
      await api.setPriceOverride(product, val);
      await onRefresh();
      await loadDetail();
      notify('Cotação atualizada', 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleResetPrice = async () => {
    setSaving(true);
    try {
      await api.deletePriceOverride(product);
      await onRefresh();
      await loadDetail();
      notify('Cotação restaurada para automático', 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSaving(false);
    }
  };

  const pos = detail?.position;

  return (
    <div className="drawer-overlay" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'flex-start',
            gap: 12,
          }}
        >
          <div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                marginBottom: 6,
                flexWrap: 'wrap',
              }}
            >
              {pos && <span className="asset-dot" style={{ background: pos.color }} />}
              <span className="badge badge-neutral">
                {pos?.asset_category || pos?.asset_type || '...'}
              </span>
              {pos?.asset_subcategory && pos.asset_subcategory !== pos.asset_category && (
                <span className="badge badge-neutral">{pos.asset_subcategory}</span>
              )}
              {pos?.ticker && <span className="badge badge-accent">{pos.ticker}</span>}
              {pos && !pos.is_open && <span className="badge badge-neg">Encerrado</span>}
            </div>
            <h2 style={{ fontSize: 18, fontWeight: 800, letterSpacing: '-0.02em' }}>
              {pos?.short_name || product}
            </h2>
            <p className="text-muted" style={{ fontSize: 12, marginTop: 3 }}>
              {product} · {pos?.institution}
            </p>
          </div>
          <button type="button" className="btn btn-icon btn-ghost" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        {loading || !pos ? (
          <div style={{ padding: 40, textAlign: 'center', color: 'var(--text-muted)' }}>
            Carregando detalhes do ativo...
          </div>
        ) : (
          <>
            <div className="grid-2" style={{ gap: 10 }}>
              <div className="kpi-card" style={{ padding: 14 }}>
                <div className="kpi-top">Saldo Atual</div>
                <div className="mono" style={{ fontSize: 20, fontWeight: 800 }}>
                  {formatBRL(pos.current_value, hideValues)}
                </div>
                <div className="text-muted" style={{ fontSize: 11.5 }}>
                  Qtd: {formatQty(pos.quantity, pos.asset_type)} · Peso {formatPct(pos.weight_pct)}
                </div>
              </div>

              <div className="kpi-card" style={{ padding: 14 }}>
                <div className="kpi-top">Lucro Não Realizado</div>
                <div
                  className={`mono ${pos.unrealized_pnl >= 0 ? 'text-pos' : 'text-neg'}`}
                  style={{ fontSize: 20, fontWeight: 800 }}
                >
                  {formatBRL(pos.unrealized_pnl, hideValues)}
                </div>
                <div className="text-muted" style={{ fontSize: 11.5 }}>
                  {formatPct(pos.unrealized_pnl_pct, true)} · Custo{' '}
                  {formatBRL(pos.cost_basis, hideValues)}
                </div>
              </div>

              <div className="kpi-card" style={{ padding: 14 }}>
                <div className="kpi-top">Preço Médio</div>
                <div className="mono" style={{ fontSize: 17, fontWeight: 700 }}>
                  {formatBRL(pos.avg_price, hideValues)}
                </div>
                <div className="text-muted" style={{ fontSize: 11.5 }}>
                  Atual: {formatBRL(pos.current_price, hideValues)} ({pos.price_source_label})
                </div>
              </div>

              <div className="kpi-card" style={{ padding: 14 }}>
                <div className="kpi-top">Realizado & Proventos</div>
                <div className="mono" style={{ fontSize: 17, fontWeight: 700 }}>
                  {formatBRL(pos.realized_pnl + pos.dividends_received, hideValues)}
                </div>
                <div className="text-muted" style={{ fontSize: 11.5 }}>
                  Vendas: {formatBRL(pos.realized_pnl, hideValues)} · Div:{' '}
                  {formatBRL(pos.dividends_received, hideValues)}
                </div>
              </div>
            </div>

            {pos.is_open && (
              <form
                onSubmit={handleSavePrice}
                style={{
                  background: 'var(--bg-surface-elevated)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 12,
                  padding: 14,
                  display: 'flex',
                  alignItems: 'flex-end',
                  gap: 10,
                  flexWrap: 'wrap',
                }}
              >
                <div className="form-field" style={{ flex: 1, minWidth: 160 }}>
                  <label htmlFor="drawer-manual-price">Atualizar Preço Unitário Manual (R$)</label>
                  <input
                    id="drawer-manual-price"
                    className="input mono"
                    value={priceInput}
                    onChange={(e) => setPriceInput(e.target.value)}
                  />
                </div>
                <button type="submit" className="btn btn-primary btn-sm" disabled={saving}>
                  <Save size={14} /> Salvar
                </button>
                {(pos.price_source === 'manual' || pos.price_source === 'market') && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={saving}
                    onClick={handleResetPrice}
                  >
                    <RotateCcw size={14} /> Auto
                  </button>
                )}
              </form>
            )}

            {detail.avg_history?.length >= 2 && (
              <div
                style={{
                  background: 'var(--bg-surface-elevated)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 12,
                  padding: 14,
                }}
              >
                <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 10 }}>
                  Evolução do Preço Médio vs. Preço de Operação
                </div>
                <div style={{ width: '100%', height: 175 }}>
                  <ResponsiveContainer>
                    <LineChart data={detail.avg_history}>
                      <CartesianGrid
                        strokeDasharray="3 3"
                        stroke="rgba(148,163,184,0.12)"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="date"
                        tickFormatter={(d) => formatDateBR(d).slice(0, 5)}
                        tick={{ fill: '#94a3b8', fontSize: 10 }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <YAxis
                        tick={{ fill: '#94a3b8', fontSize: 10 }}
                        axisLine={false}
                        tickLine={false}
                        width={58}
                      />
                      <Tooltip
                        formatter={(v) => formatBRL(v, hideValues)}
                        labelFormatter={(d) => formatDateBR(d)}
                        contentStyle={{
                          background: 'var(--bg-surface)',
                          border: '1px solid var(--border-strong)',
                          borderRadius: 8,
                          fontSize: 12,
                        }}
                      />
                      <Line
                        type="monotone"
                        dataKey="avg_price"
                        name="Preço Médio"
                        stroke="#6366f1"
                        strokeWidth={2.2}
                        dot={false}
                      />
                      <Line
                        type="monotone"
                        dataKey="tx_price"
                        name="Preço Operação"
                        stroke="#10b981"
                        strokeWidth={1.6}
                        dot={{ r: 3 }}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </div>
            )}

            <div>
              <div style={{ fontSize: 14, fontWeight: 700, marginBottom: 10 }}>
                Histórico de Movimentações ({detail.transactions.length})
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Data</th>
                      <th>Operação</th>
                      <th className="num">Qtd.</th>
                      <th className="num">Preço</th>
                      <th className="num">Total</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.transactions.map((tx) => (
                      <tr key={tx.id}>
                        <td className="mono" style={{ fontSize: 12 }}>
                          {formatDateBR(tx.date)}
                        </td>
                        <td>
                          <span className={`badge ${getOperationBadgeClass(tx.operation)}`}>
                            {tx.operation}
                          </span>
                        </td>
                        <td className="num">{formatQty(tx.quantity, tx.asset_type)}</td>
                        <td className="num">{formatBRL(tx.unit_price, hideValues)}</td>
                        <td className="num">
                          <strong>{formatBRL(tx.total_value, hideValues)}</strong>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
