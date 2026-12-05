import { Award, Coins, TrendingUp } from 'lucide-react';
import { useMemo } from 'react';
import { formatBRL, formatDateBR, formatPct, formatQty } from '../utils/format';

export default function IncomeView({ data, hideValues, onSelectAsset }) {
  const { realized_events = [], dividend_events = [], summary } = data;

  const winRate = useMemo(() => {
    if (!realized_events.length) return 0;
    const wins = realized_events.filter((e) => e.realized_pnl >= 0).length;
    return (wins / realized_events.length) * 100;
  }, [realized_events]);

  return (
    <>
      <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(3, minmax(0, 1fr))' }}>
        <div className="kpi-card">
          <div className="kpi-top">
            <span>Lucro / Prejuízo Realizado</span>
            <div className="kpi-icon">
              <TrendingUp size={17} />
            </div>
          </div>
          <div className={`kpi-value mono ${summary.realized_pnl >= 0 ? 'text-pos' : 'text-neg'}`}>
            {formatBRL(summary.realized_pnl, hideValues)}
          </div>
          <div className="kpi-meta">
            <span>{realized_events.length} operações de resgate / venda</span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Proventos Recebidos</span>
            <div
              className="kpi-icon"
              style={{ background: 'var(--info-soft)', color: 'var(--info)' }}
            >
              <Coins size={17} />
            </div>
          </div>
          <div className="kpi-value mono text-pos">
            {formatBRL(summary.total_dividends, hideValues)}
          </div>
          <div className="kpi-meta">
            <span>{dividend_events.length} pagamentos registrados</span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span>Taxa de Acerto (Resgates)</span>
            <div
              className="kpi-icon"
              style={{ background: 'var(--warning-soft)', color: 'var(--warning)' }}
            >
              <Award size={17} />
            </div>
          </div>
          <div className="kpi-value mono">{formatPct(winRate)}</div>
          <div className="kpi-meta">
            <span>Baseado no preço médio ponderado</span>
          </div>
        </div>
      </div>

      {/* Realized P&L Table */}
      <div className="card" style={{ marginBottom: 22 }}>
        <div className="card-header">
          <div>
            <div className="card-title">Resgates & Lucro Realizado</div>
            <div className="card-subtitle">
              Apuração de ganho/perda em cada resgate ou venda parcial/total
            </div>
          </div>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Data</th>
                <th>Ativo</th>
                <th>Instituição</th>
                <th className="num">Qtd.</th>
                <th className="num">Preço Médio</th>
                <th className="num">Preço Venda</th>
                <th className="num">Valor Resgatado</th>
                <th className="num">Lucro Realizado</th>
              </tr>
            </thead>
            <tbody>
              {realized_events.length === 0 ? (
                <tr>
                  <td
                    colSpan={8}
                    style={{ textAlign: 'center', padding: 28, color: 'var(--text-muted)' }}
                  >
                    Nenhum resgate ou venda registrado ainda.
                  </td>
                </tr>
              ) : (
                realized_events.map((ev) => {
                  const isPos = ev.realized_pnl >= 0;
                  return (
                    <tr
                      key={`${ev.id}-${ev.date}-${ev.product}`}
                      className="clickable"
                      onClick={() => onSelectAsset(ev.product)}
                    >
                      <td className="mono">{formatDateBR(ev.date)}</td>
                      <td>
                        <div className="asset-name">{ev.short_name}</div>
                        <div className="asset-sub">{ev.asset_type}</div>
                      </td>
                      <td style={{ color: 'var(--text-secondary)' }}>{ev.institution}</td>
                      <td className="num">{formatQty(ev.quantity, ev.asset_type)}</td>
                      <td className="num">{formatBRL(ev.avg_cost, hideValues)}</td>
                      <td className="num">{formatBRL(ev.sell_price, hideValues)}</td>
                      <td className="num">{formatBRL(ev.proceeds, hideValues)}</td>
                      <td className="num">
                        <div
                          style={{
                            display: 'inline-flex',
                            flexDirection: 'column',
                            alignItems: 'flex-end',
                            gap: 2,
                          }}
                        >
                          <strong className={isPos ? 'text-pos' : 'text-neg'}>
                            {formatBRL(ev.realized_pnl, hideValues)}
                          </strong>
                          <span
                            className={`badge ${isPos ? 'badge-pos' : 'badge-neg'}`}
                            style={{ fontSize: 10 }}
                          >
                            {formatPct(ev.realized_pnl_pct, true)}
                          </span>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Dividends Table */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Proventos & Dividendos</div>
            <div className="card-subtitle">
              Histórico de rendimentos, dividendos e JCP creditados
            </div>
          </div>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Data</th>
                <th>Ativo</th>
                <th>Tipo</th>
                <th>Instituição</th>
                <th className="num">Qtd. Base</th>
                <th className="num">Valor / Cota</th>
                <th className="num">Total Recebido</th>
              </tr>
            </thead>
            <tbody>
              {dividend_events.length === 0 ? (
                <tr>
                  <td
                    colSpan={7}
                    style={{ textAlign: 'center', padding: 28, color: 'var(--text-muted)' }}
                  >
                    Nenhum provento registrado ainda.
                  </td>
                </tr>
              ) : (
                dividend_events.map((ev) => (
                  <tr
                    key={`${ev.id}-${ev.date}-${ev.product}`}
                    className="clickable"
                    onClick={() => onSelectAsset(ev.product)}
                  >
                    <td className="mono">{formatDateBR(ev.date)}</td>
                    <td>
                      <div className="asset-name">{ev.short_name}</div>
                      <div className="asset-sub">{ev.asset_type}</div>
                    </td>
                    <td>
                      <span className="badge badge-dividend">{ev.operation}</span>
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>{ev.institution}</td>
                    <td className="num">{formatQty(ev.quantity, ev.asset_type)}</td>
                    <td className="num">{formatBRL(ev.unit_value, hideValues)}</td>
                    <td className="num">
                      <strong className="text-pos">{formatBRL(ev.total_value, hideValues)}</strong>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
