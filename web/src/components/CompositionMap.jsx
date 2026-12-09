import { ArrowLeft, Layers } from 'lucide-react';
import { useMemo, useState } from 'react';
import { ResponsiveContainer, Tooltip, Treemap } from 'recharts';
import { formatBRL, formatCompactBRL, formatPct } from '../utils/format';

const VIEW_MODES = [
  { id: 'subcategory', label: 'Subcategoria' },
  { id: 'category', label: 'Categoria' },
  { id: 'asset', label: 'Ativos' },
  { id: 'institution', label: 'Instituição' },
];

const INSTITUTION_PALETTE = [
  '#6366f1',
  '#10b981',
  '#f59e0b',
  '#ec4899',
  '#3b82f6',
  '#14b8a6',
  '#8b5cf6',
  '#f97316',
];

function getPnlHeatColor(pnlPct) {
  const val = Number(pnlPct || 0);
  if (val >= 15) return '#047857';
  if (val >= 5) return '#059669';
  if (val > 0) return '#0d9488';
  if (val === 0) return '#475569';
  if (val > -5) return '#e11d48';
  if (val > -15) return '#be123c';
  return '#9f1239';
}

function truncateText(text, maxChars) {
  const str = String(text || '');
  if (maxChars <= 3) return '';
  if (str.length <= maxChars) return str;
  return `${str.slice(0, maxChars - 1)}…`;
}

function aggregateBy(positions, keyFn, metaFn) {
  const map = new Map();
  for (const pos of positions) {
    const key = keyFn(pos);
    if (!map.has(key)) {
      map.set(key, {
        ...metaFn(pos, map.size),
        key,
        value: 0,
        costBasis: 0,
        pnl: 0,
        count: 0,
      });
    }
    const entry = map.get(key);
    entry.value += pos.current_value;
    entry.costBasis += pos.cost_basis;
    entry.pnl += pos.unrealized_pnl;
    entry.count += 1;
  }

  const total = positions.reduce((sum, p) => sum + p.current_value, 0);
  return Array.from(map.values())
    .filter((entry) => entry.value > 0)
    .map((entry) => ({
      ...entry,
      size: entry.value,
      weightPct: total > 0 ? (entry.value / total) * 100 : 0,
      pnlPct: entry.costBasis > 0 ? (entry.pnl / entry.costBasis) * 100 : 0,
    }))
    .sort((a, b) => b.value - a.value);
}

function buildAssetNodes(positions) {
  const total = positions.reduce((sum, p) => sum + p.current_value, 0);
  return positions
    .filter((p) => p.current_value > 0)
    .map((p) => ({
      key: p.product,
      name: p.short_name,
      subtitle: `${p.asset_subcategory || p.asset_type} · ${p.institution}`,
      kind: 'asset',
      product: p.product,
      color: p.color || '#6366f1',
      value: p.current_value,
      size: p.current_value,
      costBasis: p.cost_basis,
      pnl: p.unrealized_pnl,
      pnlPct: p.unrealized_pnl_pct,
      weightPct: total > 0 ? (p.current_value / total) * 100 : 0,
      count: 1,
    }))
    .sort((a, b) => b.value - a.value);
}

function CompositionTooltip({ active, payload, hideValues }) {
  if (!active || !payload?.length) return null;
  const node = payload[0]?.payload;
  if (!node?.name) return null;
  const isPos = node.pnl >= 0;

  return (
    <div className="chart-tooltip">
      <div className="chart-tooltip-title">{node.name}</div>
      {node.subtitle && (
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 6 }}>
          {node.subtitle}
        </div>
      )}
      <div className="chart-tooltip-row">
        <span>Saldo Atual</span>
        <strong>{formatBRL(node.value, hideValues)}</strong>
      </div>
      <div className="chart-tooltip-row">
        <span>Participação</span>
        <strong>{formatPct(node.weightPct)}</strong>
      </div>
      <div className="chart-tooltip-row">
        <span>Resultado</span>
        <strong className={isPos ? 'text-pos' : 'text-neg'}>
          {formatBRL(node.pnl, hideValues)} ({formatPct(node.pnlPct, true)})
        </strong>
      </div>
      <div style={{ fontSize: 10.5, color: 'var(--text-muted)', marginTop: 6 }}>
        {node.kind === 'asset'
          ? 'Clique para abrir detalhes do ativo'
          : 'Clique para explorar os itens deste grupo'}
      </div>
    </div>
  );
}

function TreemapTile(props) {
  const {
    depth,
    x,
    y,
    width,
    height,
    name,
    value,
    weightPct,
    pnlPct,
    color,
    colorMode,
    hideValues,
    onTileClick,
  } = props;

  if (depth !== 1 || width <= 4 || height <= 4) return null;

  const fill = colorMode === 'pnl' ? getPnlHeatColor(pnlPct) : color || '#6366f1';
  const showName = width >= 54 && height >= 32;
  const showPrimaryStat = width >= 54 && height >= 52;
  const showSecondaryStat = width >= 104 && height >= 74;
  const maxChars = Math.floor((width - 18) / 7.2);
  const displayName = truncateText(name, maxChars);

  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: Interactive SVG tile rendered inside Recharts Treemap
    <g
      tabIndex={0}
      aria-label={name}
      style={{ cursor: 'pointer', outline: 'none' }}
      onClick={() => onTileClick(props)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onTileClick(props);
        }
      }}
    >
      <rect
        x={x + 2}
        y={y + 2}
        width={Math.max(0, width - 4)}
        height={Math.max(0, height - 4)}
        rx={8}
        ry={8}
        fill={fill}
        fillOpacity={0.9}
        stroke="var(--bg-surface)"
        strokeWidth={1.5}
      />
      {showName && displayName && (
        <text
          x={x + 10}
          y={y + 22}
          fill="#ffffff"
          fontSize={width >= 130 ? 13 : 11.5}
          fontWeight={700}
          style={{ pointerEvents: 'none' }}
        >
          {displayName}
        </text>
      )}
      {showPrimaryStat && (
        <text
          x={x + 10}
          y={y + 40}
          fill="rgba(255,255,255,0.9)"
          fontSize={11.5}
          fontWeight={600}
          fontFamily="JetBrains Mono, ui-monospace, monospace"
          style={{ pointerEvents: 'none' }}
        >
          {colorMode === 'pnl' ? formatPct(pnlPct, true) : formatPct(weightPct)}
        </text>
      )}
      {showSecondaryStat && (
        <text
          x={x + 10}
          y={y + 57}
          fill="rgba(255,255,255,0.78)"
          fontSize={11}
          fontFamily="JetBrains Mono, ui-monospace, monospace"
          style={{ pointerEvents: 'none' }}
        >
          {colorMode === 'pnl'
            ? `${formatPct(weightPct)} · ${formatCompactBRL(value, hideValues)}`
            : formatCompactBRL(value, hideValues)}
        </text>
      )}
    </g>
  );
}

export default function CompositionMap({ positions = [], hideValues, onSelectAsset }) {
  const [viewMode, setViewMode] = useState('subcategory');
  const [colorMode, setColorMode] = useState('class');
  const [drill, setDrill] = useState(null);

  const openPositions = useMemo(
    () => positions.filter((p) => p.is_open && p.current_value > 0),
    [positions]
  );

  const nodes = useMemo(() => {
    if (openPositions.length === 0) return [];

    if (drill) {
      if (drill.level === 'category') {
        const scoped = openPositions.filter(
          (p) => (p.asset_category || p.asset_type) === drill.value
        );
        return aggregateBy(
          scoped,
          (p) => p.asset_subcategory || p.asset_type,
          (p) => ({
            name: p.asset_subcategory || p.asset_type,
            subtitle: `${drill.value}`,
            kind: 'subcategory',
            filterValue: p.asset_subcategory || p.asset_type,
            parentCategory: drill.value,
            color: p.color || '#6366f1',
          })
        );
      }

      if (drill.level === 'subcategory') {
        const scoped = openPositions.filter((p) => {
          const sub = p.asset_subcategory || p.asset_type;
          const cat = p.asset_category || p.asset_type;
          if (drill.parentCategory && cat !== drill.parentCategory) return false;
          return sub === drill.value;
        });
        return buildAssetNodes(scoped);
      }

      if (drill.level === 'institution') {
        const scoped = openPositions.filter((p) => p.institution === drill.value);
        return buildAssetNodes(scoped);
      }
    }

    if (viewMode === 'asset') return buildAssetNodes(openPositions);

    if (viewMode === 'category') {
      return aggregateBy(
        openPositions,
        (p) => p.asset_category || p.asset_type,
        (p) => ({
          name: p.asset_category || p.asset_type,
          subtitle: 'Categoria',
          kind: 'category',
          filterValue: p.asset_category || p.asset_type,
          color: p.color || '#6366f1',
        })
      );
    }

    if (viewMode === 'institution') {
      return aggregateBy(
        openPositions,
        (p) => p.institution,
        (p, idx) => ({
          name: p.institution,
          subtitle: 'Instituição',
          kind: 'institution',
          filterValue: p.institution,
          color: INSTITUTION_PALETTE[idx % INSTITUTION_PALETTE.length],
        })
      );
    }

    return aggregateBy(
      openPositions,
      (p) => `${p.asset_category || p.asset_type}::${p.asset_subcategory || p.asset_type}`,
      (p) => ({
        name: p.asset_subcategory || p.asset_type,
        subtitle: p.asset_category || p.asset_type,
        kind: 'subcategory',
        filterValue: p.asset_subcategory || p.asset_type,
        parentCategory: p.asset_category || p.asset_type,
        color: p.color || '#6366f1',
      })
    );
  }, [openPositions, viewMode, drill]);

  const handleTileClick = (tile) => {
    if (tile.kind === 'asset' && tile.product) {
      onSelectAsset(tile.product);
      return;
    }
    if (tile.kind === 'category') {
      setDrill({ level: 'category', value: tile.filterValue });
      return;
    }
    if (tile.kind === 'subcategory') {
      setDrill({
        level: 'subcategory',
        value: tile.filterValue,
        parentCategory: tile.parentCategory,
      });
      return;
    }
    if (tile.kind === 'institution') {
      setDrill({ level: 'institution', value: tile.filterValue });
    }
  };

  const handleViewModeChange = (mode) => {
    setViewMode(mode);
    setDrill(null);
  };

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Layers size={16} color="var(--accent)" />
            <h3 className="card-title">Mapa Visual da Composição</h3>
          </div>
          <div className="card-subtitle">
            Área proporcional ao saldo atual · Clique em um bloco para explorar ou abrir o ativo
          </div>
        </div>

        <div className="filter-bar">
          <div className="segmented">
            {VIEW_MODES.map((mode) => (
              <button
                key={mode.id}
                type="button"
                className={viewMode === mode.id && !drill ? 'active' : ''}
                onClick={() => handleViewModeChange(mode.id)}
              >
                {mode.label}
              </button>
            ))}
          </div>

          <div className="segmented">
            <button
              type="button"
              className={colorMode === 'class' ? 'active' : ''}
              onClick={() => setColorMode('class')}
            >
              Cor: Classe
            </button>
            <button
              type="button"
              className={colorMode === 'pnl' ? 'active' : ''}
              onClick={() => setColorMode('pnl')}
            >
              Cor: Rentab.
            </button>
          </div>
        </div>
      </div>

      {drill && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            marginBottom: 12,
            fontSize: 12.5,
          }}
        >
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              if (
                drill.level === 'subcategory' &&
                viewMode === 'category' &&
                drill.parentCategory
              ) {
                setDrill({ level: 'category', value: drill.parentCategory });
              } else {
                setDrill(null);
              }
            }}
          >
            <ArrowLeft size={13} />
            <span>Voltar</span>
          </button>
          <span className="text-muted">Carteira</span>
          {drill.level === 'subcategory' && drill.parentCategory && (
            <>
              <span className="text-muted">›</span>
              <span className="text-muted">{drill.parentCategory}</span>
            </>
          )}
          <span className="text-muted">›</span>
          <strong>{drill.value}</strong>
        </div>
      )}

      {nodes.length === 0 ? (
        <div style={{ textAlign: 'center', padding: 56, color: 'var(--text-muted)' }}>
          Nenhuma posição aberta encontrada para exibir no mapa visual.
        </div>
      ) : (
        <div style={{ width: '100%', height: 440 }}>
          <ResponsiveContainer width="100%" height="100%">
            <Treemap
              data={nodes}
              dataKey="size"
              aspectRatio={4 / 3}
              isAnimationActive={false}
              content={
                <TreemapTile
                  colorMode={colorMode}
                  hideValues={hideValues}
                  onTileClick={handleTileClick}
                />
              }
            >
              <Tooltip content={<CompositionTooltip hideValues={hideValues} />} />
            </Treemap>
          </ResponsiveContainer>
        </div>
      )}

      {colorMode === 'pnl' && nodes.length > 0 && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-end',
            gap: 10,
            marginTop: 12,
            fontSize: 11.5,
            color: 'var(--text-muted)',
            flexWrap: 'wrap',
          }}
        >
          <span>Rentabilidade:</span>
          {[
            { label: '≤ -15%', color: '#9f1239' },
            { label: '-5%', color: '#e11d48' },
            { label: '0%', color: '#475569' },
            { label: '+5%', color: '#059669' },
            { label: '≥ +15%', color: '#047857' },
          ].map((item) => (
            <span key={item.label} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <span
                style={{
                  width: 10,
                  height: 10,
                  borderRadius: 3,
                  background: item.color,
                  display: 'inline-block',
                }}
              />
              {item.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
