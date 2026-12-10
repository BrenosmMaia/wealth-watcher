import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  FileSpreadsheet,
  PlusCircle,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Table2,
  Upload,
} from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { formatBRL, formatDateTimeBR } from '../utils/format';
import AdaptiveAssetForm from './AdaptiveAssetForm';
import AdminInvitesCard from './AdminInvitesCard';

const WW_EXAMPLE_COLUMNS = [
  { name: 'Data', required: true },
  { name: 'Ativo', required: true },
  { name: 'Tipo', required: true },
  { name: 'Operação', required: true },
  { name: 'Quantidade', required: true, num: true },
  { name: 'Preço Unitário', required: true, num: true },
  { name: 'Instituição', required: true },
  { name: 'Taxa', required: false },
  { name: 'Taxas', required: false, num: true },
  { name: 'Valor Total', required: false, num: true },
];

const WW_EXAMPLE_ROWS = [
  {
    id: 'ww-1',
    date: '15/03/2026',
    asset: 'PETR4',
    type: 'Ação',
    op: 'Compra',
    qty: '100',
    price: '38,50',
    inst: 'Banco Inter',
    rate: '',
    cost: '4,90',
    total: '3.850,00',
  },
  {
    id: 'ww-2',
    date: '20/03/2026',
    asset: 'HGLG11',
    type: 'FII',
    op: 'Dividendo',
    qty: '10',
    price: '1,10',
    inst: 'Nubank',
    rate: '',
    cost: '0',
    total: '11,00',
  },
  {
    id: 'ww-3',
    date: '02/04/2026',
    asset: 'Tesouro IPCA+ 2029',
    type: 'Tesouro Direto',
    op: 'Compra',
    qty: '1',
    price: '3.200,00',
    inst: 'Banco Inter',
    rate: '',
    cost: '0',
    total: '',
  },
  {
    id: 'ww-4',
    date: '10/04/2026',
    asset: 'CDB Inter',
    type: 'Renda Fixa Pós-Fixada',
    op: 'Compra',
    qty: '1',
    price: '5.000,00',
    inst: 'Banco Inter',
    rate: '110% CDI',
    cost: '0',
    total: '',
  },
  {
    id: 'ww-5',
    date: '18/04/2026',
    asset: 'BTC',
    type: 'Criptomoeda',
    op: 'Compra',
    qty: '0,01',
    price: '510.000,00',
    inst: 'Binance',
    rate: '',
    cost: '12,00',
    total: '5.100,00',
  },
];

const B3_EXAMPLE_ROWS = [
  {
    id: 'b3-1',
    dir: 'Credito',
    date: '15/03/2026',
    mov: 'Transferência - Liquidação',
    prod: 'PETR4 - PETROLEO BRASILEIRO S.A.',
    inst: 'INTER DTVM LTDA',
    qty: '100',
    price: '38,50',
    total: '3.850,00',
  },
  {
    id: 'b3-2',
    dir: 'Credito',
    date: '20/03/2026',
    mov: 'Rendimento',
    prod: 'HGLG11 - CSHG LOGÍSTICA - FII',
    inst: 'NU INVEST CORRETORA',
    qty: '10',
    price: '1,10',
    total: '11,00',
  },
  {
    id: 'b3-3',
    dir: 'Credito',
    date: '02/04/2026',
    mov: 'Compra',
    prod: 'Tesouro Selic 2029',
    inst: 'XP INVESTIMENTOS CCTVM',
    qty: '0,5',
    price: '15.200,00',
    total: '7.600,00',
  },
];

const KINVO_EXAMPLE_ROWS = [
  {
    id: 'k-1',
    date: '15/03/2026',
    product: 'PETR4 - PETROBRAS PN',
    type: 'Ação',
    op: 'Aplicação',
    inst: 'BANCO INTER',
    price: '38,50',
    qty: '100',
    total: '3.850,00',
  },
  {
    id: 'k-2',
    date: '02/04/2026',
    product: 'Tesouro IPCA+ 2029 (NTNB Princ)',
    type: 'Tesouro Direto',
    op: 'Aplicação',
    inst: 'NUBANK',
    price: '3.200,00',
    qty: '1',
    total: '3.200,00',
  },
];

const WW_AI_PROMPT_SPEC = `Formato esperado pelo Wealth Watcher (.xlsx ou .csv):

Cabeçalho (primeira linha, CSV separado por ";" ou ","):
Data;Ativo;Tipo;Operação;Quantidade;Preço Unitário;Instituição;Taxa;Taxas;Valor Total

Colunas obrigatórias:
- Data: formato DD/MM/AAAA ou AAAA-MM-DD
- Ativo: ticker ou nome do ativo (ex.: PETR4, HGLG11, BTC, Tesouro IPCA+ 2029, CDB Inter)
- Tipo (valores aceitos): Ação, FII, BDR, ETF, Criptomoeda, Tesouro Direto, Renda Fixa Pós-Fixada, Renda Fixa Pré Fixada, Fundo, Moeda, Outros
- Operação (valores aceitos): Compra, Venda, Dividendo, JCP, Rendimento ou Desdobramento X para Y
- Quantidade: número positivo (0 permitido em Dividendo/Desdobramento)
- Preço Unitário: número maior ou igual a zero (sem símbolo "R$")
- Instituição: nome da corretora ou banco (ex.: Nubank, Banco Inter, Binance)

Colunas opcionais:
- Taxa: taxa contratada para Renda Fixa (ex.: 110% CDI ou 110 para Pós-Fixada; 14,5% a.a. ou 14,5 para Pré Fixada; deixar vazio para demais ativos)
- Taxas: custos/corretagem da operação (padrão 0)
- Valor Total: opcional — quando vazio, é calculado automaticamente (Quantidade × Preço Unitário)

Observações:
- Cada linha representa uma movimentação (sem linhas de resumo ou totais).

Exemplo:
Data;Ativo;Tipo;Operação;Quantidade;Preço Unitário;Instituição;Taxa;Taxas;Valor Total
15/03/2026;PETR4;Ação;Compra;100;38,50;Banco Inter;;4,90;3850,00
20/03/2026;HGLG11;FII;Dividendo;10;1,10;Nubank;;0;11,00
10/04/2026;CDB Inter;Renda Fixa Pós-Fixada;Compra;1;5000,00;Banco Inter;110% CDI;0;`;

function SpreadsheetExampleCard({ template, notify }) {
  const isWW = template === 'wealth_watcher';
  const isB3 = template === 'b3';
  const [copied, setCopied] = useState(false);

  const exampleTitle = isWW
    ? 'Exemplo Visual — Planilha Modelo Wealth Watcher (.xlsx ou .csv)'
    : isB3
      ? 'Exemplo Visual — Planilha Nativa da B3 (.xlsx · Movimentação ou Negociação)'
      : 'Exemplo Visual — Planilha Modelo Kinvo (.xlsx · aba Extrato)';

  const exampleSubtitle = isWW
    ? '7 colunas obrigatórias + 3 opcionais (Taxa, Taxas e Valor Total). Categoria, subcategoria e Valor Total são preenchidos automaticamente.'
    : isB3
      ? 'Exporte direto da Área do Investidor da B3 (investidor.b3.com.br → Extratos → Movimentação ou Negociação → Excel). Os dois formatos são detectados automaticamente.'
      : 'Formato secundário compatível com o extrato exportado diretamente do Kinvo.';

  const handleCopySpec = async () => {
    try {
      await navigator.clipboard.writeText(WW_AI_PROMPT_SPEC);
      setCopied(true);
      notify('Formato copiado! Cole no prompt do seu agente de IA.', 'success');
      setTimeout(() => setCopied(false), 2500);
    } catch {
      notify(
        'Não foi possível copiar automaticamente. Verifique as permissões do navegador.',
        'error'
      );
    }
  };

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Table2 size={18} color="var(--accent)" />
            {exampleTitle}
          </div>
          <div className="card-subtitle">{exampleSubtitle}</div>
        </div>
      </div>

      <div className="table-wrap">
        {isWW ? (
          <table>
            <thead>
              <tr>
                {WW_EXAMPLE_COLUMNS.map((col) => (
                  <th key={col.name} className={col.num ? 'num' : ''}>
                    <div
                      style={{
                        display: 'inline-flex',
                        flexDirection: 'column',
                        alignItems: col.num ? 'flex-end' : 'flex-start',
                        gap: 3,
                      }}
                    >
                      <span>{col.name}</span>
                      <span
                        className={`badge ${col.required ? 'badge-accent' : 'badge-neutral'}`}
                        style={{ fontSize: 9.5, padding: '1px 6px', textTransform: 'none' }}
                      >
                        {col.required ? 'Obrigatória' : 'Opcional'}
                      </span>
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {WW_EXAMPLE_ROWS.map((row) => (
                <tr key={row.id}>
                  <td className="mono">{row.date}</td>
                  <td>
                    <strong>{row.asset}</strong>
                  </td>
                  <td>
                    <span className="badge badge-neutral">{row.type}</span>
                  </td>
                  <td>{row.op}</td>
                  <td className="num">{row.qty}</td>
                  <td className="num">{row.price}</td>
                  <td>{row.inst}</td>
                  <td className="mono text-muted">{row.rate || '—'}</td>
                  <td className="num text-muted">{row.cost}</td>
                  <td className="num text-muted">{row.total || '(auto)'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : isB3 ? (
          <table>
            <thead>
              <tr>
                <th>Entrada/Saída</th>
                <th>Data</th>
                <th>Movimentação</th>
                <th>Produto</th>
                <th>Instituição</th>
                <th className="num">Quantidade</th>
                <th className="num">Preço unitário</th>
                <th className="num">Valor da Operação</th>
              </tr>
            </thead>
            <tbody>
              {B3_EXAMPLE_ROWS.map((row) => (
                <tr key={row.id}>
                  <td>{row.dir}</td>
                  <td className="mono">{row.date}</td>
                  <td>{row.mov}</td>
                  <td>
                    <strong>{row.prod}</strong>
                  </td>
                  <td>{row.inst}</td>
                  <td className="num">{row.qty}</td>
                  <td className="num">{row.price}</td>
                  <td className="num">{row.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Data</th>
                <th>Produto</th>
                <th>Tipo</th>
                <th>Descrição</th>
                <th>Instituição</th>
                <th className="num">Valor</th>
                <th className="num">Quantidade</th>
                <th className="num">Valor Total</th>
              </tr>
            </thead>
            <tbody>
              {KINVO_EXAMPLE_ROWS.map((row) => (
                <tr key={row.id}>
                  <td className="mono">{row.date}</td>
                  <td>
                    <strong>{row.product}</strong>
                  </td>
                  <td>
                    <span className="badge badge-neutral">{row.type}</span>
                  </td>
                  <td>{row.op}</td>
                  <td>{row.inst}</td>
                  <td className="num">{row.price}</td>
                  <td className="num">{row.qty}</td>
                  <td className="num">{row.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {isB3 && (
        <div
          style={{
            marginTop: 14,
            paddingTop: 12,
            borderTop: '1px solid var(--border)',
            fontSize: 12,
            color: 'var(--text-secondary)',
            lineHeight: 1.55,
          }}
        >
          <strong style={{ color: 'var(--text-primary)' }}>O que é importado:</strong> Compras,
          vendas, liquidações, dividendos, JCP, rendimentos, bonificações e desdobros (além de
          negociações fracionárias como <span className="mono">PETR4F → PETR4</span>). Linhas
          informativas da B3 (direitos de subscrição, empréstimo, transferências internas) são
          ignoradas automaticamente.
        </div>
      )}

      {isWW && (
        <div
          style={{
            marginTop: 14,
            paddingTop: 12,
            borderTop: '1px solid var(--border)',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
            gap: 10,
            fontSize: 12,
            color: 'var(--text-secondary)',
          }}
        >
          <div>
            <strong style={{ color: 'var(--text-primary)' }}>Tipos aceitos:</strong> Ação, FII, BDR,
            ETF, Criptomoeda, Tesouro Direto, Renda Fixa Pós-Fixada, Renda Fixa Pré Fixada, Fundo,
            Moeda, Outros.
          </div>
          <div>
            <strong style={{ color: 'var(--text-primary)' }}>Operações aceitas:</strong> Compra,
            Venda, Dividendo, JCP, Rendimento, Desdobramento (ex.:{' '}
            <span className="mono">Desdobramento 1 para 2</span>).
          </div>
          <div>
            <strong style={{ color: 'var(--text-primary)' }}>Datas e números:</strong>{' '}
            <span className="mono">DD/MM/AAAA</span> ou <span className="mono">AAAA-MM-DD</span>
            {' · decimais com vírgula ou ponto · CSV com '}
            <span className="mono">,</span> ou <span className="mono">;</span>.
          </div>
        </div>
      )}

      {isB3 && (
        <div
          style={{
            marginTop: 14,
            paddingTop: 12,
            borderTop: '1px solid var(--border)',
            fontSize: 12,
            color: 'var(--text-secondary)',
            lineHeight: 1.55,
          }}
        >
          <strong style={{ color: 'var(--text-primary)' }}>O que é importado:</strong> Compras,
          vendas, liquidações, dividendos, JCP, rendimentos, bonificações e desdobros (além de
          negociações fracionárias como <span className="mono">PETR4F → PETR4</span>). Linhas
          informativas da B3 (direitos de subscrição, empréstimo, transferências internas) são
          ignoradas automaticamente.
        </div>
      )}

      {isWW && (
        <div
          style={{
            marginTop: 14,
            padding: '12px 16px',
            borderRadius: 10,
            background: 'var(--accent-soft)',
            border: '1px solid rgba(99, 102, 241, 0.25)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 14,
            flexWrap: 'wrap',
          }}
        >
          <div
            style={{ display: 'flex', alignItems: 'flex-start', gap: 10, flex: 1, minWidth: 240 }}
          >
            <Sparkles size={17} color="var(--accent)" style={{ flexShrink: 0, marginTop: 2 }} />
            <div style={{ fontSize: 12.5, lineHeight: 1.5, color: 'var(--text-secondary)' }}>
              <strong style={{ color: 'var(--text-primary)' }}>Dica:</strong> Se você já tem uma
              planilha, use seu agente de IA favorito para colocá-la no formato do Wealth Watcher.
              Use o botão ao lado para copiar o formato em texto e utilizar no prompt.
            </div>
          </div>
          <button type="button" className="btn btn-sm btn-primary" onClick={handleCopySpec}>
            {copied ? <Check size={14} /> : <Copy size={14} />}
            <span>{copied ? 'Formato copiado!' : 'Copiar formato'}</span>
          </button>
        </div>
      )}
    </div>
  );
}

const TEMPLATE_DROPZONE_LABELS = {
  wealth_watcher: 'Arraste sua planilha .xlsx ou .csv aqui',
  b3: 'Arraste sua planilha da B3 (.xlsx) aqui',
  kinvo: 'Arraste sua planilha Kinvo (.xlsx) aqui',
};

function getDropzoneHeadline(uploading, template) {
  if (uploading) return 'Validando e processando planilha...';
  return TEMPLATE_DROPZONE_LABELS[template] || TEMPLATE_DROPZONE_LABELS.wealth_watcher;
}

export default function ImportSettingsView({
  onRefresh,
  onSyncQuotes,
  syncingQuotes,
  lastSyncResult,
  isAdmin = false,
  notify,
}) {
  const fileRef = useRef(null);
  const [dragging, setDragging] = useState(false);
  const [template, setTemplate] = useState('wealth_watcher');
  const [mode, setMode] = useState('merge');
  const [uploading, setUploading] = useState(false);
  const [importResult, setImportResult] = useState(null);
  const [importError, setImportError] = useState(null);

  const [settings, setSettings] = useState({
    cdi_annual: '14.15',
    ipca_annual: '4.50',
    usd_brl: '5.80',
    last_quote_sync: '',
  });
  const [defaultFile, setDefaultFile] = useState('');

  const loadSettings = useCallback(async () => {
    try {
      const res = await api.getSettings();
      if (res.settings) setSettings(res.settings);
      if (res.default_spreadsheet) setDefaultFile(res.default_spreadsheet);
    } catch (err) {
      notify(err.message, 'error');
    }
  }, [notify]);

  useEffect(() => {
    void lastSyncResult;
    loadSettings();
  }, [loadSettings, lastSyncResult]);

  const handleFile = async (file) => {
    if (!file) return;
    const lowerName = file.name.toLowerCase();
    const isWW = template === 'wealth_watcher';
    const validExt = isWW
      ? lowerName.endsWith('.xlsx') || lowerName.endsWith('.csv')
      : lowerName.endsWith('.xlsx');

    if (!validExt) {
      const msg = isWW
        ? 'Selecione um arquivo .xlsx ou .csv no Modelo Wealth Watcher'
        : 'Selecione uma planilha .xlsx exportada do Kinvo';
      setImportResult(null);
      setImportError({ message: msg, details: null });
      notify(msg, 'error');
      return;
    }

    setUploading(true);
    setImportResult(null);
    setImportError(null);
    try {
      const res = await api.importSpreadsheet(file, template, mode);
      setImportResult(res);
      await onRefresh();
      notify(`Importação concluída: ${res.inserted} novos lançamentos!`, 'success');
    } catch (err) {
      setImportError({ message: err.message, details: err.details || null });
      notify(err.message, 'error');
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const handleResetDefault = async () => {
    if (
      !window.confirm(
        'Restaurar a carteira para a planilha original do repositório? Lançamentos manuais serão removidos.'
      )
    ) {
      return;
    }
    setUploading(true);
    setImportError(null);
    try {
      const res = await api.resetDefaultSpreadsheet();
      setImportResult(res);
      await onRefresh();
      notify(`Planilha original restaurada (${res.inserted} registros)`, 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setUploading(false);
    }
  };

  const isWW = template === 'wealth_watcher';
  const isB3 = template === 'b3';
  const dropzoneHeadline = getDropzoneHeadline(uploading, template);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {/* Validated Adaptive Asset Registration */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <PlusCircle size={18} color="var(--positive)" />
              Cadastrar Ativo (Formulário Adaptativo &amp; Validado)
            </div>
            <div className="card-subtitle">
              Tickers de bolsa/cripto são validados online; Renda Fixa, Tesouro, Moedas e Fundos
              adaptam os campos obrigatórios automaticamente
            </div>
          </div>
        </div>

        <AdaptiveAssetForm
          onSuccess={onRefresh}
          notify={notify}
          submitLabel="Adicionar Ativo à Carteira"
        />
      </div>

      {/* Spreadsheet Upload */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <FileSpreadsheet size={18} color="var(--accent)" />
              Importar Planilha
            </div>
            <div className="card-subtitle">
              Escolha o modelo da planilha e importe suas movimentações com validação completa
            </div>
          </div>
        </div>

        <div
          style={{
            marginBottom: 14,
            display: 'flex',
            gap: 10,
            flexWrap: 'wrap',
            justifyContent: 'space-between',
          }}
        >
          <div className="segmented">
            <button
              type="button"
              className={isWW ? 'active' : ''}
              onClick={() => {
                setTemplate('wealth_watcher');
                setImportError(null);
                setImportResult(null);
              }}
            >
              Modelo Wealth Watcher
            </button>
            <button
              type="button"
              className={isB3 ? 'active' : ''}
              onClick={() => {
                setTemplate('b3');
                setImportError(null);
                setImportResult(null);
              }}
            >
              Modelo B3
            </button>
            <button
              type="button"
              className={template === 'kinvo' ? 'active' : ''}
              onClick={() => {
                setTemplate('kinvo');
                setImportError(null);
                setImportResult(null);
              }}
            >
              Modelo Kinvo
            </button>
          </div>

          <div className="segmented">
            <button
              type="button"
              className={mode === 'merge' ? 'active' : ''}
              onClick={() => setMode('merge')}
            >
              Mesclar
            </button>
            <button
              type="button"
              className={mode === 'replace' ? 'active' : ''}
              onClick={() => setMode('replace')}
            >
              Substituir
            </button>
          </div>
        </div>

        <input
          ref={fileRef}
          type="file"
          accept={isWW ? '.xlsx,.csv' : '.xlsx'}
          style={{ display: 'none' }}
          onChange={(e) => handleFile(e.target.files?.[0])}
        />
        <button
          type="button"
          className={`dropzone ${dragging ? 'dragging' : ''}`}
          style={{ width: '100%', font: 'inherit', color: 'inherit' }}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            handleFile(e.dataTransfer.files?.[0]);
          }}
          onClick={() => fileRef.current?.click()}
        >
          <Upload size={32} color="var(--accent)" style={{ marginBottom: 10 }} />
          <div style={{ fontWeight: 700, fontSize: 15 }}>{dropzoneHeadline}</div>
          <div className="text-muted" style={{ fontSize: 13, marginTop: 6 }}>
            {isWW
              ? 'Modelo Wealth Watcher: veja o formato exato das colunas no exemplo visual abaixo'
              : 'Formato secundário compatível com o extrato exportado do Kinvo'}
          </div>
        </button>

        {importResult && (
          <div
            style={{
              marginTop: 16,
              padding: 14,
              borderRadius: 12,
              background: 'var(--positive-bg)',
              border: '1px solid rgba(16, 185, 129, 0.28)',
              fontSize: 13,
              display: 'flex',
              alignItems: 'center',
              gap: 10,
            }}
          >
            <CheckCircle2 size={18} color="var(--positive)" />
            <div>
              <strong>{importResult.filename}</strong>: {importResult.inserted} lançamentos
              importados, {importResult.skipped || 0} duplicados ignorados.
            </div>
          </div>
        )}

        {importError && (
          <div
            style={{
              marginTop: 16,
              padding: 14,
              borderRadius: 12,
              background: 'var(--negative-bg)',
              border: '1px solid rgba(244, 63, 94, 0.35)',
              fontSize: 13,
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'flex-start', gap: 9 }}>
              <AlertTriangle size={18} color="var(--negative)" style={{ flexShrink: 0 }} />
              <div style={{ fontWeight: 700, color: 'var(--negative)' }}>{importError.message}</div>
            </div>

            {importError.details?.length > 0 && (
              <div
                className="table-wrap"
                style={{
                  background: 'var(--bg-surface)',
                  borderRadius: 8,
                  border: '1px solid var(--border)',
                  maxHeight: 260,
                  overflowY: 'auto',
                }}
              >
                <table>
                  <thead>
                    <tr>
                      <th>Linha</th>
                      <th>Coluna</th>
                      <th>Erro &amp; Como corrigir</th>
                    </tr>
                  </thead>
                  <tbody>
                    {importError.details.map((errItem) => (
                      <tr key={`${errItem.row}-${errItem.column}-${errItem.message}`}>
                        <td className="mono" style={{ whiteSpace: 'nowrap' }}>
                          {errItem.row === 1 ? 'Cabeçalho' : `Linha ${errItem.row}`}
                        </td>
                        <td style={{ whiteSpace: 'nowrap', fontWeight: 700 }}>{errItem.column}</td>
                        <td>
                          <div style={{ color: 'var(--negative)', fontWeight: 600 }}>
                            {errItem.reason}
                          </div>
                          {errItem.hint && (
                            <div className="text-muted" style={{ fontSize: 11.5, marginTop: 2 }}>
                              {errItem.hint}
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {defaultFile && (
          <div
            style={{
              marginTop: 20,
              paddingTop: 16,
              borderTop: '1px solid var(--border)',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 12,
              flexWrap: 'wrap',
            }}
          >
            <div style={{ fontSize: 12.5 }}>
              <div className="text-muted">Planilha padrão do repositório:</div>
              <strong className="mono" style={{ fontSize: 12 }}>
                {defaultFile}
              </strong>
            </div>
            <button
              type="button"
              className="btn btn-sm"
              disabled={uploading}
              onClick={handleResetDefault}
            >
              <RotateCcw size={14} /> Restaurar Original
            </button>
          </div>
        )}
      </div>

      {/* Visual Spreadsheet Example */}
      <SpreadsheetExampleCard template={template} notify={notify} />

      {/* Admin Invite Codes Management */}
      {isAdmin && <AdminInvitesCard notify={notify} />}

      {/* Compact, low-profile market sync footer bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 12,
          padding: '10px 16px',
          borderRadius: 10,
          background: 'var(--bg-surface-elevated)',
          border: '1px solid var(--border-subtle)',
          fontSize: 12,
          color: 'var(--text-muted)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
          <span style={{ fontWeight: 600, color: 'var(--text-secondary)' }}>
            Cotações &amp; Índices Automáticos
          </span>
          <span className="mono">
            CDI:{' '}
            <strong>
              {Number(settings.cdi_annual || 0)
                .toFixed(2)
                .replace('.', ',')}
              %
            </strong>
          </span>
          <span className="mono">
            IPCA 12m:{' '}
            <strong>
              {Number(settings.ipca_annual || 0)
                .toFixed(2)
                .replace('.', ',')}
              %
            </strong>
          </span>
          <span className="mono">
            USD: <strong>{formatBRL(settings.usd_brl, false)}</strong>
          </span>
          <span>Atualizado: {formatDateTimeBR(settings.last_quote_sync)}</span>
          {lastSyncResult && (
            <span className="badge badge-neutral" style={{ fontSize: 10.5 }}>
              {lastSyncResult.updated_count} atualizados
              {lastSyncResult.failed_count > 0 ? ` · ${lastSyncResult.failed_count} fallback` : ''}
            </span>
          )}
        </div>

        <button
          type="button"
          className="btn btn-sm btn-ghost"
          disabled={syncingQuotes}
          onClick={onSyncQuotes}
        >
          <RefreshCw size={13} className={syncingQuotes ? 'spin' : ''} />
          {syncingQuotes ? 'Sincronizando...' : 'Atualizar'}
        </button>
      </div>
    </div>
  );
}
