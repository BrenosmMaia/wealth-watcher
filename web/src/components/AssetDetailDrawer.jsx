import { Check, Pencil, X } from 'lucide-react';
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

const NON_RENAMABLE_TYPES = new Set(['Ação', 'FII', 'BDR', 'ETF', 'Criptomoeda']);

export default function AssetDetailDrawer({ product, hideValues, onClose, onRenamed, notify }) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [editingName, setEditingName] = useState(false);
  const [nameDraft, setNameDraft] = useState('');
  const [renaming, setRenaming] = useState(false);

  const loadDetail = useCallback(async () => {
    if (!product) return;
    setLoading(true);
    try {
      const res = await api.getPositionDetail(product);
      setDetail(res);
    } catch (err) {
      notify(err.message, 'error');
      onClose();
    } finally {
      setLoading(false);
    }
  }, [product, notify, onClose]);

  useEffect(() => {
    if (product) {
      setEditingName(false);
      loadDetail();
    }
  }, [product, loadDetail]);

  if (!product) return null;

  const pos = detail?.position;
  const canRename = Boolean(pos && !NON_RENAMABLE_TYPES.has(pos.asset_type));

  const startRename = () => {
    setNameDraft(product);
    setEditingName(true);
  };

  const cancelRename = () => {
    setEditingName(false);
    setNameDraft('');
  };

  const commitRename = async (e) => {
    e.preventDefault();
    const trimmed = nameDraft.trim().replace(/\s+/g, ' ');
    if (!trimmed) {
      notify('Informe um nome válido para o ativo', 'error');
      return;
    }
    if (trimmed === product) {
      setEditingName(false);
      return;
    }
    setRenaming(true);
    try {
      const res = await api.renameAsset(product, trimmed);
      setEditingName(false);
      notify('Nome do ativo atualizado com sucesso!', 'success');
      if (onRenamed) onRenamed(res.product);
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setRenaming(false);
    }
  };

  return (
    <div className="drawer-overlay">
      <button
        type="button"
        className="overlay-backdrop"
        aria-label="Fechar detalhes do ativo"
        onClick={onClose}
      />
      <div className="drawer" role="dialog" aria-modal="true" aria-label="Detalhes do ativo">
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
            {editingName ? (
              <form
                onSubmit={commitRename}
                style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 4 }}
              >
                <input
                  className="input"
                  style={{ flex: 1, minWidth: 220, padding: '6px 10px', fontSize: 14 }}
                  value={nameDraft}
                  onChange={(e) => setNameDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') cancelRename();
                  }}
                />
                <button
                  type="submit"
                  className="btn btn-sm btn-primary"
                  disabled={renaming}
                  title="Salvar novo nome"
                >
                  <Check size={14} />
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={renaming}
                  onClick={cancelRename}
                  title="Cancelar"
                >
                  <X size={14} />
                </button>
              </form>
            ) : (
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <h2 style={{ fontSize: 18, fontWeight: 800, letterSpacing: '-0.02em' }}>
                  {pos?.short_name || product}
                </h2>
                {canRename && (
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    style={{ padding: 4 }}
                    title="Renomear ativo"
                    onClick={startRename}
                  >
                    <Pencil size={14} />
                  </button>
                )}
              </div>
            )}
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
                  Custo médio por unidade
                </div>
              </div>

              <div className="kpi-card" style={{ padding: 14 }}>
                <div className="kpi-top">Preço Atual</div>
                <div className="mono" style={{ fontSize: 17, fontWeight: 700 }}>
                  {formatBRL(pos.current_price, hideValues)}
                </div>
                <div className="text-muted" style={{ fontSize: 11.5 }}>
                  Fonte: {pos.price_source_label}
                </div>
              </div>
            </div>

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
