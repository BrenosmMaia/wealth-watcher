import { PlusCircle, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { formatBRL, formatDateBR } from '../utils/format';
import DatePicker from './DatePicker';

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
  { id: 'CDI', label: '% do CDI' },
  { id: 'PRE', label: 'Prefixado (% a.a.)' },
  { id: 'IPCA', label: 'IPCA + (% a.a.)' },
];
const TREASURY_BONDS = ['Tesouro Selic', 'Tesouro Prefixado', 'Tesouro IPCA+'];
const CURRENCIES = [
  { code: 'USD', label: 'USD — Dólar Americano' },
  { code: 'EUR', label: 'EUR — Euro' },
  { code: 'GBP', label: 'GBP — Libra Esterlina' },
  { code: 'JPY', label: 'JPY — Iene Japonês' },
  { code: 'CHF', label: 'CHF — Franco Suíço' },
  { code: 'CAD', label: 'CAD — Dólar Canadense' },
];

function getDefaultDateIso() {
  const dt = new Date();
  dt.setFullYear(dt.getFullYear() - 1);
  return dt.toISOString().slice(0, 10);
}

function buildItemId() {
  return `sim_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

function parsePositiveNumber(raw) {
  const num = Number(String(raw).replace(',', '.'));
  return Number.isFinite(num) && num > 0 ? num : null;
}

function parseNonNegativeNumber(raw) {
  if (String(raw).trim() === '') return 0;
  const num = Number(String(raw).replace(',', '.'));
  return Number.isFinite(num) && num >= 0 ? num : null;
}

function buildSimulationItem(fields) {
  const amount = parsePositiveNumber(fields.investedAmount);
  if (!amount) {
    return { error: 'Informe um valor investido maior que zero' };
  }
  const monthly = parseNonNegativeNumber(fields.monthlyContribution);
  if (monthly === null) {
    return { error: 'Aporte mensal deve ser zero ou maior' };
  }

  const item = {
    id: buildItemId(),
    asset_kind: fields.kind,
    purchase_date: fields.purchaseDate,
    invested_amount: amount,
    monthly_contribution: monthly,
    symbol: '',
    currency_code: '',
    custom_initial_price: null,
    fixed_instrument: '',
    fixed_indexer: '',
    fixed_rate: null,
    treasury_bond: '',
    label: '',
  };

  if (fields.isMarket) {
    const cleanSym = fields.symbol.trim().toUpperCase();
    if (!cleanSym) return { error: 'Informe o ticker do ativo para simular' };
    item.symbol = cleanSym;
  } else if (fields.kind === 'Moeda') {
    item.currency_code = fields.currencyCode;
  } else if (fields.kind === 'Renda Fixa') {
    const parsedRate = parsePositiveNumber(fields.fixedRate);
    if (!parsedRate) return { error: 'Informe uma taxa maior que zero para Renda Fixa' };
    item.fixed_instrument = fields.fixedInstrument;
    item.fixed_indexer = fields.fixedIndexer;
    item.fixed_rate = parsedRate;
    item.label = fields.fixedLabel.trim();
  } else if (fields.kind === 'Tesouro Direto') {
    item.treasury_bond = fields.treasuryBond;
    if (fields.treasuryBond !== 'Tesouro Selic') {
      const parsedRate = parsePositiveNumber(fields.treasuryRate);
      if (!parsedRate) return { error: 'Informe a taxa anual do título do Tesouro Direto' };
      item.fixed_rate = parsedRate;
    }
    item.label = fields.fixedLabel.trim();
  }

  if (fields.supportsPrice && fields.customPrice.trim() !== '') {
    const parsedCustom = parsePositiveNumber(fields.customPrice);
    if (!parsedCustom) {
      return {
        error: 'Preço na data deve ser maior que zero (ou deixe em branco para automático)',
      };
    }
    const matchesAutoHint =
      fields.priceHint && Math.abs(parsedCustom - Number(fields.priceHint.price_brl)) < 0.005;
    if (!matchesAutoHint) {
      item.custom_initial_price = parsedCustom;
    }
  }

  return { item };
}

export default function SimulatorForm({ onAddItem, loading, notify }) {
  const todayIso = new Date().toISOString().slice(0, 10);
  const [kind, setKind] = useState('Ação');
  const [purchaseDate, setPurchaseDate] = useState(getDefaultDateIso);
  const [investedAmount, setInvestedAmount] = useState('1000');
  const [monthlyContribution, setMonthlyContribution] = useState('0');

  // Market & currency state
  const [symbol, setSymbol] = useState('');
  const [suggestions, setSuggestions] = useState([]);
  const [currencyCode, setCurrencyCode] = useState('USD');
  const [customPrice, setCustomPrice] = useState('');
  const [priceHint, setPriceHint] = useState(null);
  const [lookingUpPrice, setLookingUpPrice] = useState(false);

  // Fixed income & Treasury state
  const [fixedInstrument, setFixedInstrument] = useState('CDB');
  const [fixedIndexer, setFixedIndexer] = useState('CDI');
  const [fixedRate, setFixedRate] = useState('100');
  const [treasuryBond, setTreasuryBond] = useState('Tesouro Selic');
  const [treasuryRate, setTreasuryRate] = useState('6.5');
  const [fixedLabel, setFixedLabel] = useState('');

  const isMarket = MARKET_KINDS.has(kind);
  const supportsPrice = isMarket || kind === 'Moeda';

  const handleKindChange = (nextKind) => {
    setKind(nextKind);
    setSuggestions([]);
    setPriceHint(null);
    setCustomPrice('');
  };

  useEffect(() => {
    const clean = symbol.trim();
    if (!isMarket || clean.length < 2) {
      setSuggestions([]);
      return;
    }
    const timer = setTimeout(async () => {
      try {
        const res = await api.searchMarketAssets(clean, kind);
        setSuggestions(res.results || []);
      } catch {
        setSuggestions([]);
      }
    }, 300);
    return () => clearTimeout(timer);
  }, [symbol, kind, isMarket]);

  const handleLookupPrice = async () => {
    if (!supportsPrice) return;
    const cleanSym = symbol.trim().toUpperCase();
    if (isMarket && !cleanSym) {
      notify?.('Informe o ticker antes de consultar o preço histórico', 'error');
      return;
    }
    setLookingUpPrice(true);
    try {
      const res = await api.lookupSimulatorPrice({
        assetKind: kind,
        purchaseDate,
        symbol: isMarket ? cleanSym : '',
        currencyCode: kind === 'Moeda' ? currencyCode : '',
      });
      setPriceHint(res);
      setCustomPrice(String(Number(res.price_brl).toFixed(2)));
    } catch (err) {
      setPriceHint(null);
      notify?.(err.message, 'error');
    } finally {
      setLookingUpPrice(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    const { item, error } = buildSimulationItem({
      kind,
      isMarket,
      supportsPrice,
      purchaseDate,
      investedAmount,
      monthlyContribution,
      symbol,
      currencyCode,
      customPrice,
      priceHint,
      fixedInstrument,
      fixedIndexer,
      fixedRate,
      treasuryBond,
      treasuryRate,
      fixedLabel,
    });
    if (error) {
      notify?.(error, 'error');
      return;
    }

    const ok = await onAddItem(item);
    if (ok) {
      setSymbol('');
      setSuggestions([]);
      setCustomPrice('');
      setPriceHint(null);
      setFixedLabel('');
    }
  };

  const rateLabel =
    fixedIndexer === 'CDI'
      ? 'Percentual do CDI (%)'
      : fixedIndexer === 'PRE'
        ? 'Taxa Prefixada (% a.a.)'
        : 'Spread sobre IPCA (% a.a.)';

  return (
    <div className="card">
      <div style={{ marginBottom: 16 }}>
        <div className="card-title">Adicionar Ativo à Simulação</div>
        <div className="text-muted" style={{ fontSize: '0.84rem', marginTop: 4 }}>
          Teste quanto um ativo teria rendido se comprado em uma data passada. Cada ativo adicionado
          vira uma nova linha no gráfico acima.
        </div>
      </div>

      <form onSubmit={handleSubmit}>
        <div className="form-grid">
          <div className="form-field">
            <label htmlFor="sim-kind">Tipo de Ativo</label>
            <select
              id="sim-kind"
              className="select"
              value={kind}
              onChange={(e) => handleKindChange(e.target.value)}
            >
              {ASSET_KINDS.map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </div>

          {isMarket && (
            <div className="form-field">
              <label htmlFor="sim-symbol">Ticker / Símbolo</label>
              <input
                id="sim-symbol"
                className="input mono"
                value={symbol}
                onChange={(e) => {
                  setSymbol(e.target.value.toUpperCase());
                  setPriceHint(null);
                }}
                placeholder={
                  kind === 'Criptomoeda'
                    ? 'Ex: BTC, ETH, SOL'
                    : kind === 'FII'
                      ? 'Ex: HGLG11, MXRF11'
                      : 'Ex: PETR4, VALE3, AAPL'
                }
                autoComplete="off"
                required
              />
              {suggestions.length > 0 && (
                <div
                  style={{
                    marginTop: 6,
                    borderRadius: 10,
                    border: '1px solid var(--border-strong)',
                    background: 'var(--bg-surface-elevated)',
                    overflow: 'hidden',
                  }}
                >
                  {suggestions.map((sug) => (
                    <button
                      key={`${sug.symbol}-${sug.exchange}`}
                      type="button"
                      onClick={() => {
                        setSymbol(sug.symbol);
                        setSuggestions([]);
                        setPriceHint(null);
                      }}
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        width: '100%',
                        padding: '8px 12px',
                        background: 'transparent',
                        border: 'none',
                        borderBottom: '1px solid var(--border-subtle)',
                        color: 'var(--text-primary)',
                        cursor: 'pointer',
                        fontSize: 12.5,
                        textAlign: 'left',
                      }}
                    >
                      <span>
                        <strong className="mono">{sug.symbol}</strong> · {sug.name}
                      </span>
                      <span className="text-muted">{sug.exchange}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {kind === 'Moeda' && (
            <div className="form-field">
              <label htmlFor="sim-currency">Moeda</label>
              <select
                id="sim-currency"
                className="select"
                value={currencyCode}
                onChange={(e) => {
                  setCurrencyCode(e.target.value);
                  setPriceHint(null);
                }}
              >
                {CURRENCIES.map((cur) => (
                  <option key={cur.code} value={cur.code}>
                    {cur.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          {kind === 'Renda Fixa' && (
            <>
              <div className="form-field">
                <label htmlFor="sim-fixed-instrument">Título</label>
                <select
                  id="sim-fixed-instrument"
                  className="select"
                  value={fixedInstrument}
                  onChange={(e) => setFixedInstrument(e.target.value)}
                >
                  {FIXED_INSTRUMENTS.map((inst) => (
                    <option key={inst} value={inst}>
                      {inst}
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-field">
                <label htmlFor="sim-fixed-indexer">Indexador</label>
                <select
                  id="sim-fixed-indexer"
                  className="select"
                  value={fixedIndexer}
                  onChange={(e) => setFixedIndexer(e.target.value)}
                >
                  {FIXED_INDEXERS.map((idx) => (
                    <option key={idx.id} value={idx.id}>
                      {idx.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-field">
                <label htmlFor="sim-fixed-rate">{rateLabel}</label>
                <input
                  id="sim-fixed-rate"
                  type="number"
                  step="any"
                  min="0.01"
                  className="input mono"
                  value={fixedRate}
                  onChange={(e) => setFixedRate(e.target.value)}
                  placeholder={fixedIndexer === 'CDI' ? '110' : '12.5'}
                  required
                />
              </div>
              <div className="form-field">
                <label htmlFor="sim-fixed-label">Apelido (opcional)</label>
                <input
                  id="sim-fixed-label"
                  className="input"
                  value={fixedLabel}
                  onChange={(e) => setFixedLabel(e.target.value)}
                  placeholder="Ex: CDB 110% CDI"
                />
              </div>
            </>
          )}

          {kind === 'Tesouro Direto' && (
            <>
              <div className="form-field">
                <label htmlFor="sim-treasury-bond">Título do Tesouro</label>
                <select
                  id="sim-treasury-bond"
                  className="select"
                  value={treasuryBond}
                  onChange={(e) => setTreasuryBond(e.target.value)}
                >
                  {TREASURY_BONDS.map((bond) => (
                    <option key={bond} value={bond}>
                      {bond}
                    </option>
                  ))}
                </select>
              </div>
              {treasuryBond !== 'Tesouro Selic' && (
                <div className="form-field">
                  <label htmlFor="sim-treasury-rate">
                    {treasuryBond === 'Tesouro Prefixado'
                      ? 'Taxa Prefixada (% a.a.)'
                      : 'Spread sobre IPCA (% a.a.)'}
                  </label>
                  <input
                    id="sim-treasury-rate"
                    type="number"
                    step="any"
                    min="0.01"
                    className="input mono"
                    value={treasuryRate}
                    onChange={(e) => setTreasuryRate(e.target.value)}
                    placeholder={treasuryBond === 'Tesouro Prefixado' ? '13.5' : '6.5'}
                    required
                  />
                </div>
              )}
              <div className="form-field">
                <label htmlFor="sim-treasury-label">Apelido (opcional)</label>
                <input
                  id="sim-treasury-label"
                  className="input"
                  value={fixedLabel}
                  onChange={(e) => setFixedLabel(e.target.value)}
                  placeholder="Ex: Tesouro IPCA+ 2029"
                />
              </div>
            </>
          )}

          <div className="form-field">
            <label htmlFor="sim-date">Data da Compra</label>
            <DatePicker
              id="sim-date"
              value={purchaseDate}
              min="1995-01-01"
              max={todayIso}
              onChange={(next) => {
                setPurchaseDate(next);
                setPriceHint(null);
              }}
            />
          </div>

          <div className="form-field">
            <label htmlFor="sim-amount">Aporte Inicial (R$)</label>
            <input
              id="sim-amount"
              type="number"
              step="any"
              min="0.01"
              className="input mono"
              value={investedAmount}
              onChange={(e) => setInvestedAmount(e.target.value)}
              placeholder="1000"
              required
            />
          </div>

          <div className="form-field">
            <label htmlFor="sim-monthly">Aporte Mensal — DCA (R$, opcional)</label>
            <input
              id="sim-monthly"
              type="number"
              step="any"
              min="0"
              className="input mono"
              value={monthlyContribution}
              onChange={(e) => setMonthlyContribution(e.target.value)}
              placeholder="0 (aporte único)"
            />
          </div>

          {supportsPrice && (
            <div className="form-field">
              <label htmlFor="sim-custom-price">Preço na Data (R$, opcional)</label>
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  id="sim-custom-price"
                  type="number"
                  step="any"
                  min="0.0001"
                  className="input mono"
                  value={customPrice}
                  onChange={(e) => setCustomPrice(e.target.value)}
                  placeholder="Automático pela cotação"
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={handleLookupPrice}
                  disabled={lookingUpPrice}
                  title="Buscar preço histórico de fechamento nessa data"
                  style={{ whiteSpace: 'nowrap' }}
                >
                  <Search size={14} />
                  <span>{lookingUpPrice ? '...' : 'Buscar'}</span>
                </button>
              </div>
              {priceHint && (
                <div className="text-muted" style={{ fontSize: '0.75rem', marginTop: 4 }}>
                  Fechamento em {formatDateBR(priceHint.effective_date)}:{' '}
                  <strong className="mono">{formatBRL(priceHint.price_brl)}</strong>
                </div>
              )}
            </div>
          )}
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 16 }}>
          <button type="submit" className="btn btn-primary" disabled={loading}>
            <PlusCircle size={16} />
            <span>{loading ? 'Calculando histórico...' : 'Adicionar ao Gráfico'}</span>
          </button>
        </div>
      </form>
    </div>
  );
}
