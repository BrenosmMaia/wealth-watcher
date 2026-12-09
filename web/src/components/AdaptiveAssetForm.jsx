import { AlertCircle, CheckCircle2, PlusCircle, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { formatBRL } from '../utils/format';

const ASSET_KINDS = [
  'Ação',
  'BDR',
  'FII',
  'ETF',
  'Criptomoeda',
  'Renda Fixa',
  'Tesouro Direto',
  'Moeda',
  'Fundo',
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
const FUND_CATEGORIES = ['Ações', 'Renda Fixa', 'Multimercado'];

export default function AdaptiveAssetForm({ onSuccess, notify, submitLabel = 'Cadastrar Ativo' }) {
  const todayIso = new Date().toISOString().slice(0, 10);
  const [kind, setKind] = useState('Ação');
  const [date, setDate] = useState(todayIso);
  const [institution, setInstitution] = useState('Nubank');
  const [quantity, setQuantity] = useState('');
  const [unitPrice, setUnitPrice] = useState('');
  const [cost, setCost] = useState('0');
  const [notes, setNotes] = useState('');

  // Market-traded state
  const [symbol, setSymbol] = useState('');
  const [suggestions, setSuggestions] = useState([]);
  const [validating, setValidating] = useState(false);
  const [verifiedAsset, setVerifiedAsset] = useState(null);
  const [validationError, setValidationError] = useState('');

  // Fixed income state
  const [fixedInstrument, setFixedInstrument] = useState('CDB');
  const [fixedIndexer, setFixedIndexer] = useState('CDI');
  const [fixedRate, setFixedRate] = useState('100');
  const [fixedIssuer, setFixedIssuer] = useState('');
  const [maturityDate, setMaturityDate] = useState('2028-12-31');

  // Treasury state
  const [treasuryBond, setTreasuryBond] = useState('Tesouro Prefixado');
  const [maturityYear, setMaturityYear] = useState('2029');

  // Currency state
  const [currencyCode, setCurrencyCode] = useState('USD');

  // Fund state
  const [fundCategory, setFundCategory] = useState('Ações');
  const [fundName, setFundName] = useState('');
  const [fundCnpj, setFundCnpj] = useState('');

  const [submitting, setSubmitting] = useState(false);
  const isMarket = MARKET_KINDS.has(kind);

  const handleKindChange = (nextKind) => {
    setKind(nextKind);
    setVerifiedAsset(null);
    setValidationError('');
    setSuggestions([]);
  };

  useEffect(() => {
    if (
      !isMarket ||
      symbol.trim().length < 2 ||
      verifiedAsset?.symbol === symbol.trim().toUpperCase()
    ) {
      setSuggestions([]);
      return;
    }
    const timer = setTimeout(async () => {
      try {
        const res = await api.searchMarketAssets(symbol.trim(), kind);
        setSuggestions(res.results || []);
      } catch {
        setSuggestions([]);
      }
    }, 320);
    return () => clearTimeout(timer);
  }, [symbol, kind, isMarket, verifiedAsset]);

  const validateTickerOnline = async (targetSymbol) => {
    const clean = (targetSymbol ?? symbol).trim().toUpperCase();
    if (!clean) {
      setValidationError('Digite um ticker para validar online');
      return;
    }
    setValidating(true);
    setValidationError('');
    setVerifiedAsset(null);
    setSuggestions([]);
    try {
      const res = await api.lookupMarketQuote(clean, kind);
      if (res.found) {
        setVerifiedAsset(res);
        setSymbol(res.symbol);
        if (!unitPrice) {
          setUnitPrice(String(Number(res.price_brl).toFixed(2)));
        }
      } else {
        setValidationError(
          res.message ||
            `Ticker "${clean}" não encontrado ou sem conexão online. Cadastro bloqueado.`
        );
      }
    } catch (err) {
      setValidationError(`Erro ao validar ticker online: ${err.message}`);
    } finally {
      setValidating(false);
    }
  };

  const buildPayload = (qty, price, txCost) => {
    const isFixed = kind === 'Renda Fixa';
    const isTreasury = kind === 'Tesouro Direto';
    const isFund = kind === 'Fundo';
    return {
      asset_kind: kind,
      date,
      institution: institution.trim(),
      quantity: qty,
      unit_price: price,
      cost: txCost,
      notes: notes.trim(),
      symbol: isMarket ? verifiedAsset.symbol : '',
      fixed_instrument: isFixed ? fixedInstrument : '',
      fixed_indexer: isFixed ? fixedIndexer : '',
      fixed_rate: isFixed ? Number(String(fixedRate).replace(',', '.')) : null,
      fixed_issuer: isFixed ? fixedIssuer.trim() : '',
      maturity_date: isFixed ? maturityDate : '',
      treasury_bond: isTreasury ? treasuryBond : '',
      maturity_year: isTreasury ? Number(maturityYear) : null,
      currency_code: kind === 'Moeda' ? currencyCode : '',
      fund_category: isFund ? fundCategory : '',
      fund_name: isFund ? fundName.trim() : '',
      fund_cnpj: isFund ? fundCnpj.trim() : '',
    };
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isMarket && !verifiedAsset) {
      setValidationError('Valide um ticker existente online antes de cadastrar.');
      return;
    }

    const qty = Number(String(quantity).replace(',', '.'));
    const price = Number(String(unitPrice).replace(',', '.'));
    const txCost = Number(String(cost || '0').replace(',', '.')) || 0;

    if (!Number.isFinite(qty) || qty <= 0 || !Number.isFinite(price) || price <= 0) {
      notify?.('Informe quantidade e preço unitário maiores que zero', 'error');
      return;
    }

    setSubmitting(true);
    try {
      const created = await api.registerValidatedAsset(buildPayload(qty, price, txCost));
      notify?.(`Ativo "${created.product}" cadastrado com sucesso!`, 'success');
      setSymbol('');
      setVerifiedAsset(null);
      setQuantity('');
      setUnitPrice('');
      setFixedIssuer('');
      setFundName('');
      setFundCnpj('');
      setNotes('');
      await onSuccess?.(created);
    } catch (err) {
      notify?.(err.message, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit}>
      <div className="form-grid">
        <div className="form-field">
          <label htmlFor="adaptive-kind">Tipo de Ativo</label>
          <select
            id="adaptive-kind"
            className="select"
            value={kind}
            onChange={(e) => handleKindChange(e.target.value)}
          >
            {ASSET_KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </div>

        <div className="form-field">
          <label htmlFor="adaptive-inst">Instituição / Corretora</label>
          <input
            id="adaptive-inst"
            className="input"
            required
            placeholder="Ex.: Nubank, Banco Inter, Itaú, Binance"
            value={institution}
            onChange={(e) => setInstitution(e.target.value)}
          />
        </div>

        {isMarket && (
          <div className="form-field full" style={{ position: 'relative' }}>
            <label htmlFor="adaptive-symbol">Ticker Oficial (validação online obrigatória)</label>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                id="adaptive-symbol"
                className="input mono"
                required
                placeholder={
                  kind === 'Criptomoeda'
                    ? 'Ex.: BTC, ETH, SOL, ADA'
                    : 'Ex.: PETR4, HGLG11, NASD11, BSOX39, AAPL'
                }
                value={symbol}
                onChange={(e) => {
                  setSymbol(e.target.value.toUpperCase());
                  setVerifiedAsset(null);
                  setValidationError('');
                }}
              />
              <button
                type="button"
                className="btn btn-sm"
                disabled={validating}
                onClick={() => validateTickerOnline()}
              >
                <Search size={14} />
                {validating ? 'Validando...' : 'Validar Ticker'}
              </button>
            </div>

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
                {suggestions.map((s) => (
                  <button
                    key={s.yahoo_symbol}
                    type="button"
                    onClick={() => validateTickerOnline(s.symbol)}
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
                      <strong className="mono">{s.symbol}</strong> · {s.name}
                    </span>
                    <span className="text-muted">{s.exchange}</span>
                  </button>
                ))}
              </div>
            )}

            {verifiedAsset && (
              <div
                style={{
                  marginTop: 8,
                  padding: '8px 12px',
                  borderRadius: 10,
                  background: 'var(--positive-soft)',
                  color: 'var(--positive)',
                  fontSize: 12.5,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  flexWrap: 'wrap',
                }}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <CheckCircle2 size={15} />
                  <strong>{verifiedAsset.symbol}</strong> · {verifiedAsset.name} (
                  {verifiedAsset.yahoo_symbol})
                </span>
                <span className="mono">
                  Cotação atual: <strong>{formatBRL(verifiedAsset.price_brl, false)}</strong>
                </span>
              </div>
            )}

            {validationError && (
              <div
                style={{
                  marginTop: 8,
                  padding: '8px 12px',
                  borderRadius: 10,
                  background: 'var(--negative-soft)',
                  color: 'var(--negative)',
                  fontSize: 12.5,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <AlertCircle size={15} />
                <span>{validationError}</span>
              </div>
            )}
          </div>
        )}

        {kind === 'Renda Fixa' && (
          <>
            <div className="form-field">
              <label htmlFor="rf-instrument">Instrumento</label>
              <select
                id="rf-instrument"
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
              <label htmlFor="rf-indexer">Indexador</label>
              <select
                id="rf-indexer"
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
              <label htmlFor="rf-rate">
                {fixedIndexer === 'CDI' ? 'Taxa (% do CDI)' : 'Taxa Anual (% a.a.)'}
              </label>
              <input
                id="rf-rate"
                type="number"
                step="any"
                min="0.01"
                required
                className="input mono"
                placeholder={fixedIndexer === 'CDI' ? 'Ex.: 110' : 'Ex.: 13.5'}
                value={fixedRate}
                onChange={(e) => setFixedRate(e.target.value)}
              />
            </div>

            <div className="form-field">
              <label htmlFor="rf-issuer">Emissor</label>
              <input
                id="rf-issuer"
                required
                className="input"
                placeholder="Ex.: Banco Inter, Nubank, Itaú"
                value={fixedIssuer}
                onChange={(e) => setFixedIssuer(e.target.value)}
              />
            </div>

            <div className="form-field">
              <label htmlFor="rf-maturity">Data de Vencimento</label>
              <input
                id="rf-maturity"
                type="date"
                required
                className="input"
                value={maturityDate}
                onChange={(e) => setMaturityDate(e.target.value)}
              />
            </div>
          </>
        )}

        {kind === 'Tesouro Direto' && (
          <>
            <div className="form-field">
              <label htmlFor="td-bond">Título do Tesouro</label>
              <select
                id="td-bond"
                className="select"
                value={treasuryBond}
                onChange={(e) => setTreasuryBond(e.target.value)}
              >
                {TREASURY_BONDS.map((b) => (
                  <option key={b} value={b}>
                    {b}
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field">
              <label htmlFor="td-year">Ano de Vencimento</label>
              <input
                id="td-year"
                type="number"
                min="2024"
                max="2080"
                required
                className="input mono"
                value={maturityYear}
                onChange={(e) => setMaturityYear(e.target.value)}
              />
            </div>
          </>
        )}

        {kind === 'Moeda' && (
          <div className="form-field full">
            <label htmlFor="fx-code">Moeda Estrangeira</label>
            <select
              id="fx-code"
              className="select"
              value={currencyCode}
              onChange={(e) => setCurrencyCode(e.target.value)}
            >
              {CURRENCIES.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.label}
                </option>
              ))}
            </select>
          </div>
        )}

        {kind === 'Fundo' && (
          <>
            <div className="form-field">
              <label htmlFor="fund-cat">Categoria do Fundo</label>
              <select
                id="fund-cat"
                className="select"
                value={fundCategory}
                onChange={(e) => setFundCategory(e.target.value)}
              >
                {FUND_CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field">
              <label htmlFor="fund-cnpj">CNPJ do Fundo (opcional)</label>
              <input
                id="fund-cnpj"
                className="input mono"
                placeholder="00.000.000/0001-00"
                value={fundCnpj}
                onChange={(e) => setFundCnpj(e.target.value)}
              />
            </div>

            <div className="form-field full">
              <label htmlFor="fund-name">Nome Oficial do Fundo</label>
              <input
                id="fund-name"
                required
                className="input"
                placeholder="Ex.: Alaska Black FIC FIA"
                value={fundName}
                onChange={(e) => setFundName(e.target.value)}
              />
            </div>
          </>
        )}

        <div className="form-field">
          <label htmlFor="adaptive-date">Data da Compra</label>
          <input
            id="adaptive-date"
            type="date"
            required
            className="input"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </div>

        <div className="form-field">
          <label htmlFor="adaptive-qty">{kind === 'Fundo' ? 'Cotas' : 'Quantidade'}</label>
          <input
            id="adaptive-qty"
            type="number"
            step="any"
            min="0.00000001"
            required
            className="input mono"
            placeholder="Ex.: 10"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
          />
        </div>

        <div className="form-field">
          <label htmlFor="adaptive-price">
            {kind === 'Fundo' ? 'Valor da Cota (R$)' : 'Preço Unitário Pago (R$)'}
          </label>
          <input
            id="adaptive-price"
            type="number"
            step="any"
            min="0.0001"
            required
            className="input mono"
            placeholder="Ex.: 35.50"
            value={unitPrice}
            onChange={(e) => setUnitPrice(e.target.value)}
          />
        </div>

        <div className="form-field">
          <label htmlFor="adaptive-cost">Taxas / Custos (R$)</label>
          <input
            id="adaptive-cost"
            type="number"
            step="any"
            min="0"
            className="input mono"
            value={cost}
            onChange={(e) => setCost(e.target.value)}
          />
        </div>
      </div>

      <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end' }}>
        <button
          type="submit"
          className="btn btn-primary btn-sm"
          disabled={submitting || (isMarket && !verifiedAsset)}
        >
          <PlusCircle size={14} />
          {submitting ? 'Cadastrando...' : submitLabel}
        </button>
      </div>
    </form>
  );
}
