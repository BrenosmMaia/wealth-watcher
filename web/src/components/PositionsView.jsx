import { Check, ChevronDown, ChevronRight, Pencil, RotateCcw, Search, X } from 'lucide-react';
import { Fragment, useMemo, useState } from 'react';
import { api } from '../api';
import { formatBRL, formatPct, formatQty } from '../utils/format';
import CompositionMap from './CompositionMap';

function buildPositionGroups(positions, groupBy, sortBy) {
  const map = new Map();

  for (const pos of positions) {
    const category = pos.asset_category || pos.asset_type;
    const subcategory = pos.asset_subcategory || pos.asset_type;
    const key = groupBy === 'category' ? category : `${category}::${subcategory}`;
    const label = groupBy === 'category' ? category : subcategory;
    const parentCategory = groupBy === 'subcategory' && category !== subcategory ? category : null;

    if (!map.has(key)) {
      map.set(key, {
        key,
        label,
        parentCategory,
        color: pos.color,
        items: [],
        institutions: new Set(),
        costBasis: 0,
        currentValue: 0,
        unrealizedPnl: 0,
        realizedPnl: 0,
        weightPct: 0,
        openCount: 0,
      });
    }

    const group = map.get(key);
    group.items.push(pos);
    group.institutions.add(pos.institution);
    if (pos.is_open) {
      group.openCount += 1;
      group.costBasis += pos.cost_basis;
      group.currentValue += pos.current_value;
      group.unrealizedPnl += pos.unrealized_pnl;
      group.weightPct += pos.weight_pct;
    } else {
      group.realizedPnl += pos.realized_pnl;
    }
  }

  const groups = Array.from(map.values()).map((group) => ({
    ...group,
    hasOpen: group.openCount > 0,
    unrealizedPnlPct: group.costBasis > 0 ? (group.unrealizedPnl / group.costBasis) * 100 : 0,
    institutionLabel:
      group.institutions.size === 1
        ? Array.from(group.institutions)[0]
        : `${group.institutions.size} instituições`,
  }));

  return groups.sort((a, b) => {
    if (sortBy === 'value_desc') return b.currentValue - a.currentValue;
    if (sortBy === 'pnl_pct_desc') return b.unrealizedPnlPct - a.unrealizedPnlPct;
    if (sortBy === 'pnl_val_desc') return b.unrealizedPnl - a.unrealizedPnl;
    if (sortBy === 'cost_desc') return b.costBasis - a.costBasis;
    return a.label.localeCompare(b.label);
  });
}

function GroupRow({ group, isExpanded, hideValues, onToggle }) {
  const isPos = group.unrealizedPnl >= 0;
  const countLabel = `${group.items.length} ${group.items.length === 1 ? 'ativo' : 'ativos'}`;
  const subtitle = group.parentCategory ? `${group.parentCategory} · ${countLabel}` : countLabel;

  return (
    <tr
      className="group-row clickable"
      aria-expanded={isExpanded}
      onClick={() => onToggle(group.key)}
    >
      <td>
        <div className="asset-cell">
          <span className="group-chevron" aria-hidden="true">
            {isExpanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
          </span>
          <span className="asset-dot" style={{ background: group.color }} />
          <div>
            <div className="asset-name">{group.label}</div>
            <div className="asset-sub">{subtitle}</div>
          </div>
        </div>
      </td>
      <td style={{ color: 'var(--text-secondary)' }}>{group.institutionLabel}</td>
      <td className="num text-muted">—</td>
      <td className="num text-muted">—</td>
      <td className="num text-muted">—</td>
      <td className="num">{formatBRL(group.costBasis, hideValues)}</td>
      <td className="num">
        <strong>{formatBRL(group.currentValue, hideValues)}</strong>
      </td>
      <td className="num">
        {group.hasOpen ? (
          <div
            style={{
              display: 'inline-flex',
              flexDirection: 'column',
              alignItems: 'flex-end',
              gap: 2,
            }}
          >
            <span className={isPos ? 'text-pos' : 'text-neg'} style={{ fontWeight: 700 }}>
              {formatBRL(group.unrealizedPnl, hideValues)}
            </span>
            <span className={`badge ${isPos ? 'badge-pos' : 'badge-neg'}`} style={{ fontSize: 10 }}>
              {formatPct(group.unrealizedPnlPct, true)}
            </span>
          </div>
        ) : (
          <span
            className={group.realizedPnl >= 0 ? 'text-pos' : 'text-neg'}
            style={{ fontWeight: 700 }}
          >
            Realiz. {formatBRL(group.realizedPnl, hideValues)}
          </span>
        )}
      </td>
      <td className="num">{group.hasOpen ? formatPct(group.weightPct) : '—'}</td>
    </tr>
  );
}

function PositionRow({
  pos,
  indented,
  hideValues,
  isEditing,
  priceDraft,
  savingPrice,
  onSelectAsset,
  onStartEditPrice,
  onCancelEditPrice,
  onCommitPrice,
  onResetPrice,
  onPriceDraftChange,
}) {
  const isPos = pos.unrealized_pnl >= 0;

  return (
    <tr
      className={indented ? 'group-child-row clickable' : 'clickable'}
      style={{ opacity: pos.is_open ? 1 : 0.65 }}
      onClick={() => onSelectAsset(pos.product)}
    >
      <td>
        <div className="asset-cell">
          <span className="asset-dot" style={{ background: pos.color }} />
          <div>
            <div className="asset-name">{pos.short_name}</div>
            <div className="asset-sub">
              {pos.asset_category || pos.asset_type}
              {pos.asset_subcategory && pos.asset_subcategory !== pos.asset_category
                ? ` › ${pos.asset_subcategory}`
                : ''}
              {!pos.is_open && ' · Encerrado'}
            </div>
          </div>
        </div>
      </td>
      <td style={{ color: 'var(--text-secondary)' }}>{pos.institution}</td>
      <td className="num">{formatQty(pos.quantity, pos.asset_type)}</td>
      <td className="num">{pos.is_open ? formatBRL(pos.avg_price, hideValues) : '—'}</td>
      <td className="num" onClick={(e) => isEditing && e.stopPropagation()}>
        {isEditing ? (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <input
              className="input mono"
              style={{ width: 98, padding: '4px 7px', fontSize: 12 }}
              value={priceDraft}
              onChange={(e) => onPriceDraftChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') onCommitPrice(e, pos.product);
                if (e.key === 'Escape') onCancelEditPrice(e);
              }}
            />
            <button
              type="button"
              className="btn btn-sm btn-primary"
              style={{ padding: '4px 6px' }}
              disabled={savingPrice}
              onClick={(e) => onCommitPrice(e, pos.product)}
            >
              <Check size={13} />
            </button>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              style={{ padding: '4px 6px' }}
              onClick={onCancelEditPrice}
            >
              <X size={13} />
            </button>
          </div>
        ) : (
          <div
            style={{
              display: 'inline-flex',
              flexDirection: 'column',
              alignItems: 'flex-end',
              gap: 3,
            }}
          >
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <span>{formatBRL(pos.current_price, hideValues)}</span>
              {pos.is_open && (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  style={{ padding: 3 }}
                  title="Editar preço unitário manualmente"
                  onClick={(e) => onStartEditPrice(e, pos)}
                >
                  <Pencil size={12} />
                </button>
              )}
              {(pos.price_source === 'manual' || pos.price_source === 'market') && (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  style={{ padding: 3 }}
                  title="Restaurar preço automático"
                  onClick={(e) => onResetPrice(e, pos.product)}
                >
                  <RotateCcw size={12} />
                </button>
              )}
            </div>
            <span
              className={`badge ${
                pos.price_source === 'market'
                  ? 'badge-pos'
                  : pos.price_source === 'manual'
                    ? 'badge-accent'
                    : 'badge-neutral'
              }`}
              style={{ fontSize: 10, padding: '1px 6px' }}
            >
              {pos.price_source_label}
            </span>
          </div>
        )}
      </td>
      <td className="num">{formatBRL(pos.cost_basis, hideValues)}</td>
      <td className="num">
        <strong>{formatBRL(pos.current_value, hideValues)}</strong>
      </td>
      <td className="num">
        {pos.is_open ? (
          <div
            style={{
              display: 'inline-flex',
              flexDirection: 'column',
              alignItems: 'flex-end',
              gap: 2,
            }}
          >
            <span className={isPos ? 'text-pos' : 'text-neg'} style={{ fontWeight: 700 }}>
              {formatBRL(pos.unrealized_pnl, hideValues)}
            </span>
            <span className={`badge ${isPos ? 'badge-pos' : 'badge-neg'}`} style={{ fontSize: 10 }}>
              {formatPct(pos.unrealized_pnl_pct, true)}
            </span>
          </div>
        ) : (
          <span
            className={pos.realized_pnl >= 0 ? 'text-pos' : 'text-neg'}
            style={{ fontWeight: 700 }}
          >
            Realiz. {formatBRL(pos.realized_pnl, hideValues)}
          </span>
        )}
      </td>
      <td className="num">{pos.is_open ? formatPct(pos.weight_pct) : '—'}</td>
    </tr>
  );
}

export default function PositionsView({
  positions = [],
  initialCategoryFilter = 'all',
  initialSubcategoryFilter = 'all',
  hideValues,
  onSelectAsset,
  onRefresh,
  notify,
}) {
  const [search, setSearch] = useState('');
  const [categoryFilter, setCategoryFilter] = useState(initialCategoryFilter);
  const [subcategoryFilter, setSubcategoryFilter] = useState(initialSubcategoryFilter);
  const [instFilter, setInstFilter] = useState('all');
  const [showClosed, setShowClosed] = useState(false);
  const [groupBy, setGroupBy] = useState('subcategory');
  const [expandedGroups, setExpandedGroups] = useState({});
  const [sortBy, setSortBy] = useState('value_desc');
  const [editingPriceFor, setEditingPriceFor] = useState(null);
  const [priceDraft, setPriceDraft] = useState('');
  const [savingPrice, setSavingPrice] = useState(false);

  const assetCategories = useMemo(
    () => Array.from(new Set(positions.map((p) => p.asset_category || p.asset_type))).sort(),
    [positions]
  );

  const assetSubcategories = useMemo(() => {
    const scoped =
      categoryFilter === 'all'
        ? positions
        : positions.filter((p) => (p.asset_category || p.asset_type) === categoryFilter);
    return Array.from(new Set(scoped.map((p) => p.asset_subcategory || p.asset_type))).sort();
  }, [positions, categoryFilter]);

  const institutions = useMemo(
    () => Array.from(new Set(positions.map((p) => p.institution))).sort(),
    [positions]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = positions.filter((p) => {
      if (!showClosed && !p.is_open) return false;
      const cat = p.asset_category || p.asset_type;
      const sub = p.asset_subcategory || p.asset_type;
      if (categoryFilter !== 'all' && cat !== categoryFilter) return false;
      if (subcategoryFilter !== 'all' && sub !== subcategoryFilter) return false;
      if (instFilter !== 'all' && p.institution !== instFilter) return false;
      if (q) {
        const hit =
          p.product.toLowerCase().includes(q) ||
          p.short_name.toLowerCase().includes(q) ||
          p.ticker?.toLowerCase().includes(q) ||
          p.institution.toLowerCase().includes(q) ||
          cat.toLowerCase().includes(q) ||
          sub.toLowerCase().includes(q);
        if (!hit) return false;
      }
      return true;
    });

    return [...list].sort((a, b) => {
      if (sortBy === 'value_desc') return b.current_value - a.current_value;
      if (sortBy === 'pnl_pct_desc') return b.unrealized_pnl_pct - a.unrealized_pnl_pct;
      if (sortBy === 'pnl_val_desc') return b.unrealized_pnl - a.unrealized_pnl;
      if (sortBy === 'cost_desc') return b.cost_basis - a.cost_basis;
      return a.short_name.localeCompare(b.short_name);
    });
  }, [positions, search, categoryFilter, subcategoryFilter, instFilter, showClosed, sortBy]);

  const groups = useMemo(() => {
    if (groupBy === 'none') return [];
    return buildPositionGroups(filtered, groupBy, sortBy);
  }, [filtered, groupBy, sortBy]);

  const totals = useMemo(() => {
    return filtered.reduce(
      (acc, p) => {
        if (p.is_open) {
          acc.value += p.current_value;
          acc.cost += p.cost_basis;
          acc.pnl += p.unrealized_pnl;
        }
        return acc;
      },
      { value: 0, cost: 0, pnl: 0 }
    );
  }, [filtered]);

  const toggleGroup = (key) => {
    setExpandedGroups((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const startEditPrice = (e, pos) => {
    e.stopPropagation();
    setEditingPriceFor(pos.product);
    setPriceDraft(String(Number(pos.current_price || 0).toFixed(2)));
  };

  const cancelEditPrice = (e) => {
    e.stopPropagation();
    setEditingPriceFor(null);
    setPriceDraft('');
  };

  const commitPrice = async (e, product) => {
    e.stopPropagation();
    const parsed = Number(String(priceDraft).replace(',', '.'));
    if (!Number.isFinite(parsed) || parsed <= 0) {
      notify('Informe um preço unitário válido maior que zero', 'error');
      return;
    }
    setSavingPrice(true);
    try {
      await api.setPriceOverride(product, parsed);
      await onRefresh();
      setEditingPriceFor(null);
      notify('Cotação manual salva com sucesso', 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSavingPrice(false);
    }
  };

  const resetPrice = async (e, product) => {
    e.stopPropagation();
    try {
      await api.deletePriceOverride(product);
      await onRefresh();
      notify('Cotação restaurada para cálculo automático', 'success');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const renderPositionRow = (pos, indented) => (
    <PositionRow
      key={pos.product}
      pos={pos}
      indented={indented}
      hideValues={hideValues}
      isEditing={editingPriceFor === pos.product}
      priceDraft={priceDraft}
      savingPrice={savingPrice}
      onSelectAsset={onSelectAsset}
      onStartEditPrice={startEditPrice}
      onCancelEditPrice={cancelEditPrice}
      onCommitPrice={commitPrice}
      onResetPrice={resetPrice}
      onPriceDraftChange={setPriceDraft}
    />
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Posições da Carteira</div>
            <div className="card-subtitle">
              {filtered.length} {filtered.length === 1 ? 'ativo exibido' : 'ativos exibidos'}
              {groupBy !== 'none' && groups.length > 0 && (
                <>
                  {' '}
                  · {groups.length}{' '}
                  {groupBy === 'category'
                    ? groups.length === 1
                      ? 'categoria'
                      : 'categorias'
                    : groups.length === 1
                      ? 'subcategoria'
                      : 'subcategorias'}
                </>
              )}{' '}
              · Saldo filtrado:{' '}
              <strong className="mono">{formatBRL(totals.value, hideValues)}</strong> · Resultado:{' '}
              <strong className={`mono ${totals.pnl >= 0 ? 'text-pos' : 'text-neg'}`}>
                {formatBRL(totals.pnl, hideValues)}
              </strong>
            </div>
          </div>

          <label
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 8,
              fontSize: 13,
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <input
              type="checkbox"
              checked={showClosed}
              onChange={(e) => setShowClosed(e.target.checked)}
            />
            Mostrar encerrados
          </label>
        </div>

        {/* Filters */}
        <div className="filter-bar" style={{ marginBottom: 16 }}>
          <div className="search-wrap">
            <Search size={15} />
            <input
              className="input"
              placeholder="Buscar ativo, ticker ou instituição..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>

          <select
            className="select"
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value);
              setSubcategoryFilter('all');
            }}
          >
            <option value="all">Todas categorias</option>
            {assetCategories.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>

          <select
            className="select"
            value={subcategoryFilter}
            onChange={(e) => setSubcategoryFilter(e.target.value)}
          >
            <option value="all">Todas subcategorias</option>
            {assetSubcategories.map((sub) => (
              <option key={sub} value={sub}>
                {sub}
              </option>
            ))}
          </select>

          <select
            className="select"
            value={instFilter}
            onChange={(e) => setInstFilter(e.target.value)}
          >
            <option value="all">Todas instituições</option>
            {institutions.map((inst) => (
              <option key={inst} value={inst}>
                {inst}
              </option>
            ))}
          </select>

          <select
            className="select"
            aria-label="Agrupar por"
            value={groupBy}
            onChange={(e) => {
              setGroupBy(e.target.value);
              setExpandedGroups({});
            }}
          >
            <option value="subcategory">Agrupar por: Subcategoria</option>
            <option value="category">Agrupar por: Categoria</option>
            <option value="none">Agrupar por: Não agrupar</option>
          </select>

          <select className="select" value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
            <option value="value_desc">Ordenar: Maior saldo</option>
            <option value="pnl_pct_desc">Ordenar: Maior rentabilidade %</option>
            <option value="pnl_val_desc">Ordenar: Maior lucro R$</option>
            <option value="cost_desc">Ordenar: Maior aplicado</option>
            <option value="name_asc">Ordenar: Nome A–Z</option>
          </select>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Ativo</th>
                <th>Instituição</th>
                <th className="num">Qtd.</th>
                <th className="num">Preço Médio</th>
                <th className="num">Preço Atual</th>
                <th className="num">Aplicado</th>
                <th className="num">Saldo Atual</th>
                <th className="num">Resultado</th>
                <th className="num">Peso</th>
              </tr>
            </thead>
            <tbody>
              {groupBy === 'none'
                ? filtered.map((pos) => renderPositionRow(pos, false))
                : groups.map((group) => {
                    const isExpanded = Boolean(expandedGroups[group.key]);
                    return (
                      <Fragment key={group.key}>
                        <GroupRow
                          group={group}
                          isExpanded={isExpanded}
                          hideValues={hideValues}
                          onToggle={toggleGroup}
                        />
                        {isExpanded && group.items.map((pos) => renderPositionRow(pos, true))}
                      </Fragment>
                    );
                  })}
              {filtered.length === 0 && (
                <tr>
                  <td
                    colSpan={9}
                    style={{ textAlign: 'center', padding: 32, color: 'var(--text-muted)' }}
                  >
                    Nenhum ativo encontrado com os filtros aplicados.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <CompositionMap positions={filtered} hideValues={hideValues} onSelectAsset={onSelectAsset} />
    </div>
  );
}
