import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Calendar,
  FlaskConical,
  Globe,
  Landmark,
  Minus,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import {
  Area,
  CartesianGrid,
  ComposedChart,
  LabelList,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import { formatBRL, formatDateBR } from '../utils/format';
import { getTabCache, setTabCache } from '../utils/tabCache';
import { PageSkeleton } from './Skeleton';

const INDICATOR_META = {
  IPCA: { label: 'IPCA (% a.a.)', suffix: '%' },
  Selic: { label: 'Selic (% a.a.)', suffix: '%' },
  'PIB Total': { label: 'PIB Total (%)', suffix: '%' },
  Câmbio: { label: 'Câmbio (R$/US$)', suffix: '' },
};

function formatNumBR(value, decimals = 2) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
  return Number(value).toLocaleString('pt-BR', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function TrendBadge({ trend, previous, suffix = '' }) {
  if (previous === null || previous === undefined) {
    return <span className="text-muted">—</span>;
  }
  const color =
    trend === 'up' ? 'var(--negative)' : trend === 'down' ? 'var(--positive)' : 'var(--text-muted)';
  const Icon = trend === 'up' ? ArrowUpRight : trend === 'down' ? ArrowDownRight : Minus;
  return (
    <span
      className="mono"
      style={{ display: 'inline-flex', alignItems: 'center', gap: 2, fontSize: '0.73rem', color }}
      title={`Anterior: ${formatNumBR(previous)}${suffix}`}
    >
      <Icon size={12} />
      {formatNumBR(previous)}
      {suffix}
    </span>
  );
}

function getActionWord(deltaBps) {
  if (deltaBps > 0) return 'Subir';
  if (deltaBps < 0) return 'Reduzir';
  return 'Manter';
}

function ProbabilityBars({ items, emptyMessage }) {
  if (!items || items.length === 0) {
    return (
      <div className="text-muted" style={{ fontSize: '0.84rem', padding: '16px 0' }}>
        {emptyMessage}
      </div>
    );
  }
  const topProb = Math.max(...items.map((item) => Number(item.probability) || 0));
  return (
    <div className="macro-prob-list">
      {items.map((item) => {
        const prob = Number(item.probability) || 0;
        const isLeader = prob === topProb && topProb > 0;
        const barOpacity = isLeader
          ? 1
          : Math.max(0.25, Math.min(0.45, topProb > 0 ? (prob / topProb) * 0.5 : 0.35));
        const actionWord = getActionWord(item.delta_bps);
        const detailLabel =
          item.delta_bps === 0 ? item.label.replace(/^Manter\s*/i, '') : item.label;
        return (
          <div key={item.label} className="macro-prob-item">
            <div className="macro-prob-header">
              <span style={{ fontWeight: isLeader ? 700 : 400 }}>
                {actionWord} {detailLabel}
              </span>
              <span
                className="mono"
                style={{
                  fontWeight: isLeader ? 700 : 400,
                  color: isLeader ? 'var(--text-primary)' : 'var(--text-secondary)',
                }}
              >
                {formatNumBR(prob, 1)}%
              </span>
            </div>
            <div className="progress-track" style={{ height: 8 }}>
              <div
                className="progress-fill"
                style={{
                  width: `${Math.min(100, Math.max(0, prob))}%`,
                  background: 'var(--accent)',
                  opacity: barOpacity,
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

function MacroKpiStrip({ kpis, copom, fed }) {
  const treasury10y = (fed.treasuries || []).find((t) => t.tenor === '10Y');
  const hasFedRange = kpis.fed_funds_target_low != null && kpis.fed_funds_target_high != null;
  let fedDisplay = '—';
  if (hasFedRange) {
    fedDisplay = `${formatNumBR(kpis.fed_funds_target_low)}–${formatNumBR(kpis.fed_funds_target_high)}%`;
  } else if (kpis.fed_funds_effective != null) {
    fedDisplay = `${formatNumBR(kpis.fed_funds_effective)}%`;
  }

  return (
    <div className="kpi-grid">
      <div className="kpi-card">
        <div className="kpi-label">Selic Meta (BCB)</div>
        <div className="kpi-value mono">
          {kpis.selic_target == null ? '—' : `${formatNumBR(kpis.selic_target)}% a.a.`}
        </div>
        <div className="kpi-sub">
          {copom.days_until_meeting == null
            ? 'Agenda COPOM indisponível'
            : `Próx. COPOM em ${copom.days_until_meeting}d (${formatDateBR(copom.next_meeting_date)})`}
        </div>
      </div>

      <div className="kpi-card">
        <div className="kpi-label">Fed Funds (EUA)</div>
        <div className="kpi-value mono">{fedDisplay}</div>
        <div className="kpi-sub">
          {fed.days_until_meeting == null
            ? 'Agenda FOMC indisponível'
            : `Próx. FOMC em ${fed.days_until_meeting}d (${formatDateBR(fed.next_meeting_date)})`}
        </div>
      </div>

      <div className="kpi-card">
        <div className="kpi-label">IPCA 12 meses</div>
        <div className="kpi-value mono">
          {kpis.ipca_12m == null ? '—' : `${formatNumBR(kpis.ipca_12m)}%`}
        </div>
        <div className="kpi-sub">
          {kpis.rate_spread_br_us == null
            ? 'Acumulado oficial BCB'
            : `Spread BR × EUA: +${formatNumBR(kpis.rate_spread_br_us)} p.p.`}
        </div>
      </div>

      <div className="kpi-card">
        <div className="kpi-label">Dólar & Treasury 10Y</div>
        <div className="kpi-value mono">
          {kpis.usd_brl == null ? '—' : `R$ ${formatNumBR(kpis.usd_brl)}`}
        </div>
        <div className="kpi-sub">
          {treasury10y
            ? `US Treasury 10Y: ${formatNumBR(treasury10y.yield_pct)}% a.a.`
            : 'Referência de mercado'}
        </div>
      </div>
    </div>
  );
}

function ThermometersGrid({ copom, fed }) {
  return (
    <div className="macro-two-col">
      <div className="card">
        <div className="card-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Landmark size={17} color="var(--accent)" />
            <div>
              <h3 className="card-title">Termômetro COPOM (BCB)</h3>
              <div className="text-muted" style={{ fontSize: '0.76rem' }}>
                {copom.meeting_label ? `Reunião ${copom.meeting_label}` : 'Próxima reunião'}
                {copom.next_meeting_date ? ` · ${formatDateBR(copom.next_meeting_date)}` : ''}
                {copom.respondents ? ` · ${copom.respondents} instituições` : ''}
              </div>
            </div>
          </div>
          <span className="badge badge-neutral">BR</span>
        </div>
        <ProbabilityBars
          items={copom.probabilities}
          emptyMessage="Distribuição de expectativas do COPOM indisponível no momento."
        />
        <div className="macro-source-note">Fonte: {copom.source}</div>
      </div>

      <div className="card">
        <div className="card-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Globe size={17} color="var(--accent)" />
            <div>
              <h3 className="card-title">Termômetro FED (FOMC)</h3>
              <div className="text-muted" style={{ fontSize: '0.76rem' }}>
                {fed.next_meeting_date
                  ? `Decisão em ${formatDateBR(fed.next_meeting_date)}`
                  : 'Próxima reunião'}
                {fed.contract_symbol ? ` · Contrato ${fed.contract_symbol}` : ''}
                {fed.implied_rate == null ? '' : ` · Implícita ${formatNumBR(fed.implied_rate)}%`}
              </div>
            </div>
          </div>
          <span className="badge badge-neutral">EUA</span>
        </div>
        <ProbabilityBars
          items={fed.probabilities}
          emptyMessage="Probabilidades implícitas dos futuros Fed Funds (ZQ) indisponíveis no momento."
        />
        <div className="macro-source-note">Fonte: {fed.source}</div>
      </div>
    </div>
  );
}

function FocusChart({ chartMode, focus, years }) {
  const tooltipStyle = {
    background: 'var(--bg-surface)',
    border: '1px solid var(--border)',
    borderRadius: 10,
  };

  if (chartMode === 'selic' && (focus.selic_meetings || []).length > 0) {
    const selicData = focus.selic_meetings.map((item) => ({
      ...item,
      band: item.min != null && item.max != null ? [item.min, item.max] : null,
    }));
    return (
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={selicData}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
          <XAxis dataKey="meeting" stroke="var(--text-muted)" fontSize={12} />
          <YAxis
            stroke="var(--text-muted)"
            fontSize={12}
            domain={['auto', 'auto']}
            tickFormatter={(v) => `${v}%`}
          />
          <Tooltip
            formatter={(val, name) => [`${formatNumBR(val)}%`, name]}
            contentStyle={tooltipStyle}
          />
          <Area
            type="monotone"
            dataKey="band"
            fill="#6366f1"
            fillOpacity={0.14}
            stroke="none"
            tooltipType="none"
          />
          <Line
            type="monotone"
            dataKey="max"
            name="Máximo"
            stroke="#6366f1"
            strokeOpacity={0.65}
            strokeWidth={1.5}
            strokeDasharray="4 4"
            dot={false}
          />
          <Line
            type="monotone"
            dataKey="median"
            name="Mediana Focus"
            stroke="#6366f1"
            strokeWidth={2.8}
            dot={{ r: 3.5, fill: '#6366f1' }}
            activeDot={{ r: 5 }}
          />
          <Line
            type="monotone"
            dataKey="min"
            name="Mínimo"
            stroke="#6366f1"
            strokeOpacity={0.65}
            strokeWidth={1.5}
            strokeDasharray="4 4"
            dot={false}
          />
        </ComposedChart>
      </ResponsiveContainer>
    );
  }

  if (chartMode === 'history' && (focus.history || []).length > 0) {
    return (
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={focus.history}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
          <XAxis
            dataKey="date"
            stroke="var(--text-muted)"
            fontSize={12}
            tickFormatter={(d) => formatDateBR(d).slice(0, 5)}
          />
          <YAxis
            stroke="var(--text-muted)"
            fontSize={12}
            domain={['auto', 'auto']}
            tickFormatter={(v) => `${v}%`}
          />
          <Tooltip
            labelFormatter={(d) => formatDateBR(d)}
            formatter={(val, name) => [`${formatNumBR(val)}%`, name]}
            contentStyle={tooltipStyle}
          />
          <Line
            type="monotone"
            dataKey="selic_current"
            name={`Selic ${years[0] || ''}`}
            stroke="#8B5CF6"
            strokeWidth={2}
            dot={{ r: 3 }}
          />
          <Line
            type="monotone"
            dataKey="selic_next"
            name={`Selic ${years[1] || ''}`}
            stroke="#06B6D4"
            strokeWidth={2}
            dot={{ r: 3 }}
          />
          <Line
            type="monotone"
            dataKey="ipca_current"
            name={`IPCA ${years[0] || ''}`}
            stroke="#F59E0B"
            strokeWidth={2}
            dot={{ r: 3 }}
          />
          <Line
            type="monotone"
            dataKey="ipca_next"
            name={`IPCA ${years[1] || ''}`}
            stroke="#10B981"
            strokeWidth={2}
            dot={{ r: 3 }}
          />
        </LineChart>
      </ResponsiveContainer>
    );
  }

  return (
    <div
      className="text-muted"
      style={{
        height: '100%',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        fontSize: '0.85rem',
      }}
    >
      Série histórica indisponível no momento.
    </div>
  );
}

function FocusSection({ focus }) {
  const [focusMode, setFocusMode] = useState('general');
  const [chartMode, setChartMode] = useState('selic');
  const years = focus.years || [];
  const activeTable = focusMode === 'top5' ? focus.top5 || {} : focus.general || {};
  const indicators = Object.keys(activeTable);

  return (
    <div className="card">
      <div className="card-header" style={{ flexWrap: 'wrap', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <TrendingUp size={17} color="var(--accent)" />
          <div>
            <h3 className="card-title">Boletim Focus — Expectativas de Mercado (BCB)</h3>
            <div className="text-muted" style={{ fontSize: '0.76rem' }}>
              Mediana atual comparada a 1 semana e 4 semanas atrás
            </div>
          </div>
        </div>

        <div className="segmented">
          <button
            type="button"
            className={focusMode === 'general' ? 'active' : ''}
            onClick={() => setFocusMode('general')}
          >
            Mercado Geral
          </button>
          <button
            type="button"
            className={focusMode === 'top5' ? 'active' : ''}
            onClick={() => setFocusMode('top5')}
          >
            Top 5
          </button>
        </div>
      </div>

      <div className="table-wrap" style={{ marginTop: 8 }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>Indicador</th>
              {years.map((yr) => (
                <th key={yr} style={{ textAlign: 'right' }}>
                  {yr}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {indicators.map((ind) => {
              const meta = INDICATOR_META[ind] || { label: ind, suffix: '' };
              const entries = activeTable[ind] || [];
              return (
                <tr key={ind}>
                  <td style={{ fontWeight: 600 }}>{meta.label}</td>
                  {years.map((yr) => {
                    const cell = entries.find((e) => e.year === yr);
                    return (
                      <td key={yr} style={{ textAlign: 'right' }}>
                        <div className="mono" style={{ fontWeight: 700 }}>
                          {cell?.median == null ? '—' : `${formatNumBR(cell.median)}${meta.suffix}`}
                        </div>
                        <div
                          style={{
                            display: 'flex',
                            justifyContent: 'flex-end',
                            gap: 8,
                            marginTop: 2,
                          }}
                        >
                          <span className="text-muted" style={{ fontSize: '0.68rem' }}>
                            1s:
                          </span>
                          <TrendBadge
                            trend={cell?.trend_1w}
                            previous={cell?.week_1}
                            suffix={meta.suffix}
                          />
                          <span className="text-muted" style={{ fontSize: '0.68rem' }}>
                            4s:
                          </span>
                          <TrendBadge
                            trend={cell?.trend_4w}
                            previous={cell?.week_4}
                            suffix={meta.suffix}
                          />
                        </div>
                      </td>
                    );
                  })}
                </tr>
              );
            })}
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
          marginTop: 20,
          marginBottom: 10,
        }}
      >
        <div style={{ fontWeight: 600, fontSize: '0.88rem' }}>
          {chartMode === 'selic'
            ? 'Trajetória esperada da Selic por reunião do COPOM (% a.a.)'
            : `Evolução semanal do Focus (${years[0] || ''} vs. ${years[1] || ''})`}
        </div>
        <div className="segmented">
          <button
            type="button"
            className={chartMode === 'selic' ? 'active' : ''}
            onClick={() => setChartMode('selic')}
          >
            Curva Selic
          </button>
          <button
            type="button"
            className={chartMode === 'history' ? 'active' : ''}
            onClick={() => setChartMode('history')}
          >
            Histórico Focus
          </button>
        </div>
      </div>

      <div style={{ width: '100%', height: 240 }}>
        <FocusChart chartMode={chartMode} focus={focus} years={years} />
      </div>
    </div>
  );
}

function ExposureSection({ exposure, hideValues, onNavigate }) {
  const sensitivity = exposure.selic_sensitivity || null;
  const isPositiveDiff = (sensitivity?.annual_diff_focus_y2 || 0) >= 0;

  return (
    <div className="card">
      <div className="card-header" style={{ flexWrap: 'wrap', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <ShieldCheck size={17} color="var(--accent)" />
          <div>
            <h3 className="card-title">Impacto na sua Carteira — Exposição Macro</h3>
            <div className="text-muted" style={{ fontSize: '0.76rem' }}>
              Distribuição das suas posições abertas por fator macroeconômico
            </div>
          </div>
        </div>
        {onNavigate && (
          <button type="button" className="btn btn-sm" onClick={() => onNavigate('simulator')}>
            <FlaskConical size={14} />
            <span>Abrir Simulador</span>
          </button>
        )}
      </div>

      <div className="macro-two-col" style={{ marginTop: 10 }}>
        <div className="alloc-list">
          {(exposure.factors || []).map((item) => (
            <div key={item.factor}>
              <div className="alloc-item-top">
                <span className="alloc-item-name">
                  <span className="asset-dot" style={{ background: item.color }} />
                  {item.factor}
                </span>
                <span className="mono">
                  {formatBRL(item.value, hideValues)} ({formatNumBR(item.pct, 1)}%)
                </span>
              </div>
              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{
                    width: `${Math.min(100, Number(item.pct) || 0)}%`,
                    background: item.color,
                  }}
                />
              </div>
            </div>
          ))}
        </div>

        <div className="macro-sensitivity-box">
          <div style={{ fontWeight: 700, fontSize: '0.9rem', marginBottom: 8 }}>
            Sensibilidade Pós-Fixada (Cenário Focus)
          </div>
          {sensitivity && sensitivity.post_fixed_value > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: '0.84rem' }}>
              <div className="text-muted">
                Sua parcela em <strong>Pós-fixado (CDI/Selic)</strong> hoje é de{' '}
                <strong className="mono" style={{ color: 'var(--text-primary)' }}>
                  {formatBRL(sensitivity.post_fixed_value, hideValues)}
                </strong>
                .
              </div>
              <div className="macro-sens-row">
                <span>
                  Rendimento bruto anual (Selic {formatNumBR(sensitivity.current_selic)}%)
                </span>
                <strong className="mono">
                  {formatBRL(sensitivity.annual_income_current, hideValues)}/ano
                </strong>
              </div>
              <div className="macro-sens-row">
                <span>
                  Projeção Focus {sensitivity.focus_year_2_label} (Selic{' '}
                  {formatNumBR(sensitivity.focus_year_2_selic)}%)
                </span>
                <strong className="mono">
                  {formatBRL(sensitivity.annual_income_focus_y2, hideValues)}/ano
                </strong>
              </div>
              <div
                className="macro-sens-row"
                style={{
                  borderTop: '1px solid var(--border-subtle)',
                  paddingTop: 8,
                  marginTop: 2,
                }}
              >
                <span>Variação estimada</span>
                <strong
                  className="mono"
                  style={{ color: isPositiveDiff ? 'var(--positive)' : 'var(--negative)' }}
                >
                  {isPositiveDiff ? '+' : ''}
                  {formatBRL(sensitivity.monthly_diff_focus_y2, hideValues)}/mês (
                  {isPositiveDiff ? '+' : ''}
                  {formatBRL(sensitivity.annual_diff_focus_y2, hideValues)}/ano)
                </strong>
              </div>
            </div>
          ) : (
            <div className="text-muted" style={{ fontSize: '0.84rem' }}>
              Adicione posições em Renda Fixa Pós-Fixada (CDI/Selic) ou aguarde o carregamento da
              Selic para calcular a sensibilidade ao cenário Focus.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

const TENOR_YEARS = { '3M': 0.25, '5Y': 5, '10Y': 10, '30Y': 30 };

function formatTenorAxis(years) {
  if (years < 1) return '3M';
  return `${years}A`;
}

function TreasuriesAndCalendar({ treasuries, calendar }) {
  const y3m = treasuries.find((t) => t.tenor === '3M')?.yield_pct;
  const y10y = treasuries.find((t) => t.tenor === '10Y')?.yield_pct;
  const slope10y3m = y3m != null && y10y != null ? Number((y10y - y3m).toFixed(2)) : null;
  const curveData = treasuries
    .map((t) => ({ ...t, maturityYears: TENOR_YEARS[t.tenor] ?? 0 }))
    .filter((t) => t.maturityYears > 0);

  return (
    <div className="macro-two-col">
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">Curva de Juros EUA (Treasuries)</h3>
            {slope10y3m != null && (
              <div className="text-muted" style={{ fontSize: '0.75rem' }}>
                Inclinação 10A − 3M:{' '}
                <strong
                  className="mono"
                  style={{ color: slope10y3m >= 0 ? 'var(--positive)' : 'var(--negative)' }}
                >
                  {slope10y3m >= 0 ? '+' : ''}
                  {formatNumBR(slope10y3m)} p.p. ({slope10y3m >= 0 ? 'normal' : 'invertida'})
                </strong>
              </div>
            )}
          </div>
          <span className="badge badge-neutral">Vencimentos EUA</span>
        </div>
        {curveData.length > 0 ? (
          <>
            <div style={{ width: '100%', height: 190, marginTop: 8 }}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={curveData} margin={{ top: 24, right: 24, left: 4, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                  <XAxis
                    type="number"
                    dataKey="maturityYears"
                    domain={[0, 32]}
                    ticks={curveData.map((d) => d.maturityYears)}
                    tickFormatter={formatTenorAxis}
                    stroke="var(--text-muted)"
                    fontSize={12}
                  />
                  <YAxis
                    stroke="var(--text-muted)"
                    fontSize={12}
                    domain={['dataMin - 0.3', 'dataMax + 0.3']}
                    tickFormatter={(v) => `${Number(v).toFixed(1)}%`}
                  />
                  <Tooltip
                    labelFormatter={(v) => `Vencimento: ${formatTenorAxis(Number(v))}`}
                    formatter={(val) => [`${formatNumBR(val)}% a.a.`, 'Yield']}
                    contentStyle={{
                      background: 'var(--bg-surface)',
                      border: '1px solid var(--border)',
                      borderRadius: 10,
                    }}
                  />
                  <Line
                    type="monotone"
                    dataKey="yield_pct"
                    stroke="#6366f1"
                    strokeWidth={2.5}
                    dot={{ r: 5, fill: '#6366f1', strokeWidth: 2, stroke: 'var(--bg-surface)' }}
                    activeDot={{ r: 6.5 }}
                  >
                    <LabelList
                      dataKey="yield_pct"
                      position="top"
                      offset={10}
                      formatter={(v) => `${formatNumBR(v)}%`}
                      style={{ fill: 'var(--text-primary)', fontSize: 11, fontWeight: 600 }}
                    />
                  </Line>
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="macro-treasury-grid" style={{ marginTop: 8 }}>
              {curveData.map((t) => (
                <div key={t.tenor} className="macro-treasury-item">
                  <div className="text-muted" style={{ fontSize: '0.72rem', fontWeight: 600 }}>
                    US {t.tenor} ({t.symbol})
                  </div>
                  <div className="mono" style={{ fontSize: '0.98rem', fontWeight: 700 }}>
                    {formatNumBR(t.yield_pct)}%
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : (
          <div className="text-muted" style={{ fontSize: '0.84rem', padding: '12px 0' }}>
            Taxas dos Treasuries americanos indisponíveis no momento.
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Calendar size={17} color="var(--accent)" />
            <h3 className="card-title">Calendário de Decisões</h3>
          </div>
          <span className="badge badge-neutral">COPOM & FOMC</span>
        </div>
        <div className="macro-calendar-list">
          {calendar.map((ev) => (
            <div key={`${ev.region}-${ev.date}`} className="macro-calendar-item">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span className="badge badge-neutral">{ev.region}</span>
                <span style={{ fontWeight: 600, fontSize: '0.85rem' }}>{ev.event}</span>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div className="mono" style={{ fontSize: '0.84rem', fontWeight: 600 }}>
                  {formatDateBR(ev.date)}
                </div>
                <div className="text-muted" style={{ fontSize: '0.72rem' }}>
                  {ev.days_until === 0 ? 'Hoje' : `em ${ev.days_until} dias`}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export default function MacroScenarioView({ hideValues, refreshKey = 0, onNavigate, notify }) {
  const cacheKey = `macro:${refreshKey}`;
  const cachedInitial = getTabCache(cacheKey);
  const [data, setData] = useState(() => cachedInitial || null);
  const [loading, setLoading] = useState(() => !cachedInitial);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');

  const loadScenario = useCallback(
    async (forceRefresh = false) => {
      if (!forceRefresh) {
        const cached = getTabCache(cacheKey);
        if (cached) {
          setData(cached);
          setLoading(false);
          return;
        }
      }
      if (forceRefresh) setRefreshing(true);
      else setLoading(true);
      setError('');
      try {
        const res = await api.getMacroScenario(forceRefresh);
        setTabCache(cacheKey, res);
        setData(res);
        if (forceRefresh) {
          notify?.('Cenário Macro atualizado com dados mais recentes!', 'success');
        }
      } catch (err) {
        setError(err.message || 'Não foi possível carregar o cenário macro.');
        if (forceRefresh) {
          notify?.(`Erro ao atualizar cenário macro: ${err.message}`, 'error');
        }
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [cacheKey, notify]
  );

  useEffect(() => {
    loadScenario(false);
  }, [loadScenario]);

  if (loading && !data) {
    return <PageSkeleton variant="macro" />;
  }

  if (error && !data) {
    return (
      <div className="card" style={{ textAlign: 'center', padding: 48 }}>
        <div style={{ color: 'var(--negative)', fontWeight: 600, marginBottom: 8 }}>
          Não foi possível carregar o Cenário Macro
        </div>
        <div className="text-muted" style={{ marginBottom: 16 }}>
          {error}
        </div>
        <button type="button" className="btn btn-primary" onClick={() => loadScenario(true)}>
          Tentar novamente
        </button>
      </div>
    );
  }

  const kpis = data.kpis || {};
  const focus = data.focus || {};
  const copom = data.copom || {};
  const fed = data.fed || {};

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="macro-toolbar">
        <div className="text-muted" style={{ fontSize: '0.82rem' }}>
          {focus.reference_date
            ? `Último Boletim Focus: ${formatDateBR(focus.reference_date)}`
            : 'Panorama consolidado de expectativas macroeconômicas'}
          {kpis.fed_effective_date ? ` · NY Fed: ${formatDateBR(kpis.fed_effective_date)}` : ''}
        </div>
        <button
          type="button"
          className="btn btn-sm"
          disabled={refreshing}
          onClick={() => loadScenario(true)}
        >
          <RefreshCw size={14} className={refreshing ? 'spin' : ''} />
          <span>{refreshing ? 'Atualizando...' : 'Atualizar fontes'}</span>
        </button>
      </div>

      {data.warnings?.length > 0 && (
        <div className="ww-warning-banner">
          <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
          <div>
            <strong>Atenção:</strong> {data.warnings.join(' ')}
          </div>
        </div>
      )}

      <MacroKpiStrip kpis={kpis} copom={copom} fed={fed} />
      <ThermometersGrid copom={copom} fed={fed} />
      <FocusSection focus={focus} />
      <TreasuriesAndCalendar treasuries={fed.treasuries || []} calendar={data.calendar || []} />
      <ExposureSection
        exposure={data.portfolio_exposure || {}}
        hideValues={hideValues}
        onNavigate={onNavigate}
      />
    </div>
  );
}
