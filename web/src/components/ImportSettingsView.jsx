import {
  CheckCircle2,
  FileSpreadsheet,
  PlusCircle,
  RefreshCw,
  RotateCcw,
  Save,
  Sliders,
  Upload,
} from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { formatBRL, formatDateTimeBR } from '../utils/format';
import AdaptiveAssetForm from './AdaptiveAssetForm';

export default function ImportSettingsView({
  onRefresh,
  onSyncQuotes,
  syncingQuotes,
  lastSyncResult,
  notify,
}) {
  const fileRef = useRef(null);
  const [dragging, setDragging] = useState(false);
  const [mode, setMode] = useState('merge');
  const [uploading, setUploading] = useState(false);
  const [importResult, setImportResult] = useState(null);

  const [settings, setSettings] = useState({
    cdi_annual: '14.15',
    ipca_annual: '4.50',
    usd_brl: '5.80',
    last_quote_sync: '',
  });
  const [defaultFile, setDefaultFile] = useState('');
  const [savingSettings, setSavingSettings] = useState(false);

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
    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      notify('Selecione uma planilha .xlsx exportada do Kinvo', 'error');
      return;
    }
    setUploading(true);
    try {
      const res = await api.importKinvo(file, mode);
      setImportResult(res);
      await onRefresh();
      notify(`Importação concluída: ${res.inserted} novos lançamentos!`, 'success');
    } catch (err) {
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

  const handleSaveSettings = async (e) => {
    e.preventDefault();
    setSavingSettings(true);
    try {
      await api.updateSettings({
        cdi_annual: Number(String(settings.cdi_annual).replace(',', '.')),
        ipca_annual: Number(String(settings.ipca_annual).replace(',', '.')),
        usd_brl: Number(String(settings.usd_brl).replace(',', '.')),
      });
      await onRefresh();
      notify('Parâmetros de rentabilidade atualizados!', 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSavingSettings(false);
    }
  };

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

      <div className="grid-2">
        {/* Kinvo Upload */}
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <FileSpreadsheet size={18} color="var(--accent)" />
                Importar Extrato Kinvo (.xlsx)
              </div>
              <div className="card-subtitle">
                Atualize sua carteira enviando novos extratos exportados do Kinvo
              </div>
            </div>
          </div>

          <div style={{ marginBottom: 14, display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <div className="segmented">
              <button
                type="button"
                className={mode === 'merge' ? 'active' : ''}
                onClick={() => setMode('merge')}
              >
                Mesclar (sem duplicar)
              </button>
              <button
                type="button"
                className={mode === 'replace' ? 'active' : ''}
                onClick={() => setMode('replace')}
              >
                Substituir carteira
              </button>
            </div>
          </div>

          <div
            className={`dropzone ${dragging ? 'dragging' : ''}`}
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
            <input
              ref={fileRef}
              type="file"
              accept=".xlsx"
              style={{ display: 'none' }}
              onChange={(e) => handleFile(e.target.files?.[0])}
            />
            <Upload size={32} color="var(--accent)" style={{ marginBottom: 10 }} />
            <div style={{ fontWeight: 700, fontSize: 15 }}>
              {uploading ? 'Processando planilha...' : 'Arraste sua planilha .xlsx aqui'}
            </div>
            <div className="text-muted" style={{ fontSize: 13, marginTop: 6 }}>
              ou clique para selecionar do computador (suporta Aplicações, Resgates, Dividendos e
              Desdobramentos)
            </div>
          </div>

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

        {/* Benchmarks & Market Sync */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div className="card">
            <div className="card-header">
              <div>
                <div
                  className="card-title"
                  style={{ display: 'flex', alignItems: 'center', gap: 8 }}
                >
                  <Sliders size={18} color="var(--accent-secondary)" />
                  Taxas & Índices de Referência
                </div>
                <div className="card-subtitle">
                  Usados no cálculo automático de Renda Fixa (CDI / Pré), Tesouro IPCA+ e Dólar
                </div>
              </div>
            </div>

            <form onSubmit={handleSaveSettings}>
              <div className="form-grid">
                <div className="form-field">
                  <label htmlFor="setting-cdi">CDI Anual (% a.a.)</label>
                  <input
                    id="setting-cdi"
                    type="number"
                    step="0.01"
                    className="input mono"
                    value={settings.cdi_annual}
                    onChange={(e) => setSettings((s) => ({ ...s, cdi_annual: e.target.value }))}
                  />
                </div>

                <div className="form-field">
                  <label htmlFor="setting-ipca">IPCA Anual Est. (% a.a.)</label>
                  <input
                    id="setting-ipca"
                    type="number"
                    step="0.01"
                    className="input mono"
                    value={settings.ipca_annual}
                    onChange={(e) => setSettings((s) => ({ ...s, ipca_annual: e.target.value }))}
                  />
                </div>

                <div className="form-field full">
                  <label htmlFor="setting-usd">Cotação Dólar de Referência (R$)</label>
                  <input
                    id="setting-usd"
                    type="number"
                    step="0.0001"
                    className="input mono"
                    value={settings.usd_brl}
                    onChange={(e) => setSettings((s) => ({ ...s, usd_brl: e.target.value }))}
                  />
                </div>
              </div>

              <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end' }}>
                <button type="submit" className="btn btn-primary btn-sm" disabled={savingSettings}>
                  <Save size={14} /> {savingSettings ? 'Salvando...' : 'Salvar Parâmetros'}
                </button>
              </div>
            </form>
          </div>

          <div className="card">
            <div className="card-header">
              <div>
                <div className="card-title">Sincronização de Cotações Online</div>
                <div className="card-subtitle">
                  Última atualização: {formatDateTimeBR(settings.last_quote_sync)}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-sm btn-secondary"
                disabled={syncingQuotes}
                onClick={onSyncQuotes}
              >
                <RefreshCw size={14} className={syncingQuotes ? 'spin' : ''} />
                {syncingQuotes ? 'Sincronizando...' : 'Atualizar Agora'}
              </button>
            </div>
            <p className="text-muted" style={{ fontSize: 13, lineHeight: 1.5 }}>
              Busca automaticamente cotações de criptomoedas (CoinGecko / Yahoo), ações e BDRs da B3
              (Yahoo Finance), câmbio USD/BRL (AwesomeAPI) e taxa Selic/CDI (Banco Central).
              Cotações editadas manualmente são preservadas.
            </p>

            {lastSyncResult && (
              <div style={{ marginTop: 14, fontSize: 12.5 }}>
                <div style={{ display: 'flex', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
                  <span className="badge badge-pos">
                    {lastSyncResult.updated_count} atualizados
                  </span>
                  {lastSyncResult.failed_count > 0 && (
                    <span className="badge badge-neutral">
                      {lastSyncResult.failed_count} mantidos em fallback
                    </span>
                  )}
                </div>
                {lastSyncResult.updated?.length > 0 && (
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {lastSyncResult.updated.map((u) => (
                      <span key={u.product} className="badge badge-neutral mono">
                        {u.ticker}: {formatBRL(u.price, false)}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
