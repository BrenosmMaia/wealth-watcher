import { Download, Pencil, Plus, Search, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import { formatBRL, formatDateBR, formatQty, getOperationBadgeClass } from '../utils/format';
import { getTabCache, setTabCache } from '../utils/tabCache';
import DatePicker from './DatePicker';

export default function TransactionsView({
  hideValues,
  onNewTransaction,
  onEditTransaction,
  onSelectAsset,
  onRefresh,
  refreshKey,
  notify,
}) {
  const [search, setSearch] = useState('');
  const [assetType, setAssetType] = useState('all');
  const [institution, setInstitution] = useState('all');
  const [operation, setOperation] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');

  const txCacheKey = `tx:${refreshKey}:${search}:${assetType}:${institution}:${operation}:${dateFrom}:${dateTo}`;
  const cachedInitial = getTabCache(txCacheKey);
  const [rows, setRows] = useState(() => cachedInitial?.transactions || []);
  const [filtersMeta, setFiltersMeta] = useState(
    () => cachedInitial?.filters || { asset_types: [], institutions: [], products: [] }
  );
  const [loading, setLoading] = useState(() => !cachedInitial);

  const load = useCallback(async () => {
    const cached = getTabCache(txCacheKey);
    if (cached) {
      setRows(cached.transactions || []);
      setFiltersMeta(cached.filters || { asset_types: [], institutions: [], products: [] });
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const res = await api.getTransactions({
        search,
        asset_type: assetType,
        institution,
        operation,
        date_from: dateFrom,
        date_to: dateTo,
      });
      setTabCache(txCacheKey, res);
      setRows(res.transactions || []);
      setFiltersMeta(res.filters || { asset_types: [], institutions: [], products: [] });
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setLoading(false);
    }
  }, [txCacheKey, search, assetType, institution, operation, dateFrom, dateTo, notify]);

  useEffect(() => {
    if (getTabCache(txCacheKey)) {
      load();
      return undefined;
    }
    const timer = setTimeout(load, 150);
    return () => clearTimeout(timer);
  }, [load, txCacheKey]);

  const totals = useMemo(() => {
    return rows.reduce(
      (acc, tx) => {
        const op = (tx.operation || '').toLowerCase();
        if (op.includes('resgate') || op.includes('venda')) acc.sells += tx.total_value;
        else if (op.includes('dividendo') || op.includes('jcp') || op.includes('rendimento')) {
          acc.divs += tx.total_value;
        } else if (!op.includes('desdobramento')) {
          acc.buys += tx.total_value;
        }
        return acc;
      },
      { buys: 0, sells: 0, divs: 0 }
    );
  }, [rows]);

  const handleDelete = async (e, tx) => {
    e.stopPropagation();
    if (!window.confirm(`Excluir lançamento de ${tx.product} (${formatDateBR(tx.date)})?`)) {
      return;
    }
    try {
      await api.deleteTransaction(tx.id);
      await onRefresh();
      notify('Lançamento excluído', 'success');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleExportCsv = async () => {
    try {
      await api.exportTransactionsCsv();
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="card-title">Extrato de Movimentações</div>
          <div className="card-subtitle">
            {rows.length} lançamentos · Aplicações:{' '}
            <strong className="mono text-pos">{formatBRL(totals.buys, hideValues)}</strong> ·
            Resgates:{' '}
            <strong className="mono text-neg">{formatBRL(totals.sells, hideValues)}</strong> ·
            Proventos: <strong className="mono">{formatBRL(totals.divs, hideValues)}</strong>
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="btn btn-sm" onClick={handleExportCsv}>
            <Download size={14} /> Exportar CSV
          </button>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => onNewTransaction(filtersMeta)}
          >
            <Plus size={14} /> Novo Lançamento
          </button>
        </div>
      </div>

      <div className="filter-bar" style={{ marginBottom: 16 }}>
        <div className="search-wrap">
          <Search size={15} />
          <input
            className="input"
            placeholder="Buscar produto, nota ou instituição..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <select className="select" value={assetType} onChange={(e) => setAssetType(e.target.value)}>
          <option value="all">Todas classes</option>
          {filtersMeta.asset_types.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>

        <select
          className="select"
          value={institution}
          onChange={(e) => setInstitution(e.target.value)}
        >
          <option value="all">Todas instituições</option>
          {filtersMeta.institutions.map((inst) => (
            <option key={inst} value={inst}>
              {inst}
            </option>
          ))}
        </select>

        <select className="select" value={operation} onChange={(e) => setOperation(e.target.value)}>
          <option value="all">Todas operações</option>
          <option value="Aplicação">Aplicação</option>
          <option value="Resgate">Resgate</option>
          <option value="Dividendos">Dividendos</option>
          <option value="Desdobramento">Desdobramento</option>
        </select>

        <DatePicker
          value={dateFrom}
          onChange={setDateFrom}
          placeholder="Data inicial"
          ariaLabel="Data inicial"
          allowClear
          style={{ width: 158 }}
        />
        <DatePicker
          value={dateTo}
          onChange={setDateTo}
          placeholder="Data final"
          ariaLabel="Data final"
          allowClear
          style={{ width: 158 }}
        />
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Data</th>
              <th>Produto</th>
              <th>Classe</th>
              <th>Operação</th>
              <th>Instituição</th>
              <th className="num">Qtd.</th>
              <th className="num">Valor Unit.</th>
              <th className="num">Total</th>
              <th className="num">Ações</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td
                  colSpan={9}
                  style={{ textAlign: 'center', padding: 32, color: 'var(--text-muted)' }}
                >
                  Carregando movimentações...
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td
                  colSpan={9}
                  style={{ textAlign: 'center', padding: 32, color: 'var(--text-muted)' }}
                >
                  Nenhum lançamento encontrado para os filtros escolhidos.
                </td>
              </tr>
            ) : (
              rows.map((tx) => (
                <tr
                  key={tx.id}
                  className="clickable"
                  onClick={(e) => {
                    if (e.target.closest('button')) return;
                    onSelectAsset(tx.product);
                  }}
                >
                  <td className="mono" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
                    {formatDateBR(tx.date)}
                  </td>
                  <td>
                    <div className="asset-name" style={{ fontSize: 13 }}>
                      {tx.product.length > 40 ? `${tx.product.slice(0, 40)}…` : tx.product}
                    </div>
                    {tx.notes && <div className="asset-sub">{tx.notes}</div>}
                  </td>
                  <td>
                    <span className="badge badge-neutral">{tx.asset_type}</span>
                  </td>
                  <td>
                    <span className={`badge ${getOperationBadgeClass(tx.operation)}`}>
                      {tx.operation}
                    </span>
                  </td>
                  <td style={{ color: 'var(--text-secondary)' }}>{tx.institution}</td>
                  <td className="num">{formatQty(tx.quantity, tx.asset_type)}</td>
                  <td className="num">{formatBRL(tx.unit_price, hideValues)}</td>
                  <td className="num">
                    <strong>{formatBRL(tx.total_value, hideValues)}</strong>
                  </td>
                  <td className="num">
                    <div style={{ display: 'inline-flex', gap: 4 }}>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        style={{ padding: 5 }}
                        title="Editar"
                        onClick={() => onEditTransaction(tx, filtersMeta)}
                      >
                        <Pencil size={13} />
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        style={{ padding: 5, color: 'var(--negative)' }}
                        title="Excluir"
                        onClick={(e) => handleDelete(e, tx)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
