import { X } from 'lucide-react';
import { useEffect, useState } from 'react';
import AdaptiveAssetForm from './AdaptiveAssetForm';

const ASSET_TYPES = [
  'Renda Fixa Pós-Fixada',
  'Renda Fixa Pré Fixada',
  'Tesouro Direto',
  'Ação',
  'BDR',
  'FII',
  'Fundo',
  'Criptomoeda',
  'Moeda',
  'Outros',
];

const OPERATIONS = [
  'Aplicação',
  'Resgate',
  'Dividendos',
  'JCP',
  'Rendimento',
  'Desdobramento 1 para 2.00',
];

export default function TransactionModal({
  initialTx,
  suggestions,
  onClose,
  onSave,
  onRefresh,
  notify,
}) {
  const isEdit = Boolean(initialTx?.id);
  const [modalMode, setModalMode] = useState(isEdit ? 'existing' : 'new_asset');
  const todayIso = new Date().toISOString().slice(0, 10);

  const [form, setForm] = useState({
    date: initialTx?.date || todayIso,
    product: initialTx?.product || '',
    asset_type: initialTx?.asset_type || 'Ação',
    operation: initialTx?.operation || 'Aplicação',
    institution: initialTx?.institution || 'Nubank',
    unit_price: initialTx?.unit_price ?? '',
    quantity: initialTx?.quantity ?? '',
    cost: initialTx?.cost ?? 0,
    total_value: initialTx?.total_value ?? '',
    notes: initialTx?.notes || '',
  });
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const up = parseFloat(form.unit_price);
    const qt = parseFloat(form.quantity);
    if (
      Number.isFinite(up) &&
      Number.isFinite(qt) &&
      !form.operation.toLowerCase().includes('desdobramento')
    ) {
      const calc = (up * qt).toFixed(2);
      setForm((prev) => ({ ...prev, total_value: calc }));
    }
  }, [form.unit_price, form.quantity, form.operation]);

  const setField = (key, val) => setForm((prev) => ({ ...prev, [key]: val }));

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!form.product.trim()) return;
    setSubmitting(true);
    try {
      await onSave(
        {
          date: form.date,
          product: form.product.trim(),
          asset_type: form.asset_type,
          operation: form.operation.trim(),
          institution: form.institution.trim(),
          unit_price: parseFloat(form.unit_price) || 0,
          quantity: parseFloat(form.quantity) || 0,
          cost: parseFloat(form.cost) || 0,
          total_value: parseFloat(form.total_value) || 0,
          notes: form.notes.trim(),
        },
        initialTx?.id
      );
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="overlay center" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div>
            <h2 style={{ fontSize: '1.1rem', fontWeight: 800 }}>
              {isEdit ? 'Editar Lançamento' : 'Novo Lançamento'}
            </h2>
            <div className="asset-sub">
              Registre aportes, resgates, dividendos ou eventos corporativos
            </div>
          </div>
          <button type="button" className="btn btn-ghost btn-icon" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        {!isEdit && (
          <div style={{ padding: '12px 22px 0' }}>
            <div className="segmented">
              <button
                type="button"
                className={modalMode === 'new_asset' ? 'active' : ''}
                onClick={() => setModalMode('new_asset')}
              >
                Novo Ativo (Validado)
              </button>
              <button
                type="button"
                className={modalMode === 'existing' ? 'active' : ''}
                onClick={() => setModalMode('existing')}
              >
                Movimentar Ativo Existente
              </button>
            </div>
          </div>
        )}

        {!isEdit && modalMode === 'new_asset' ? (
          <div className="modal-body">
            <AdaptiveAssetForm
              notify={notify}
              submitLabel="Cadastrar na Carteira"
              onSuccess={async () => {
                await onRefresh?.();
                onClose();
              }}
            />
          </div>
        ) : (
        {!isEdit && (
          <div style={{ padding: '12px 22px 0' }}>
            <div className="segmented">
              <button
                type="button"
                className={modalMode === 'new_asset' ? 'active' : ''}
                onClick={() => setModalMode('new_asset')}
              >
                Novo Ativo (Validado)
              </button>
              <button
                type="button"
                className={modalMode === 'existing' ? 'active' : ''}
                onClick={() => setModalMode('existing')}
              >
                Movimentar Ativo Existente
              </button>
            </div>
          </div>
        )}

        {!isEdit && modalMode === 'new_asset' ? (
          <div className="modal-body">
            <AdaptiveAssetForm
              notify={notify}
              submitLabel="Cadastrar na Carteira"
              onSuccess={async () => {
                await onRefresh?.();
                onClose();
              }}
            />
          </div>
        ) : (
          <form onSubmit={handleSubmit}>
            <div className="modal-body">
              <div className="form-grid">
                <div className="form-field">
                  <label htmlFor="tx-date">Data</label>
                  <input
                    id="tx-date"
                    type="date"
                    className="input"
                    required
                    value={form.date}
                    onChange={(e) => setField('date', e.target.value)}
                  />
                </div>

                <div className="form-field">
                  <label htmlFor="tx-operation">Operação</label>
                  <input
                    id="tx-operation"
                    type="text"
                    list="operation-list"
                    className="input"
                    required
                    value={form.operation}
                    onChange={(e) => setField('operation', e.target.value)}
                  />
                  <datalist id="operation-list">
                    {OPERATIONS.map((op) => (
                      <option key={op} value={op} />
                    ))}
                  </datalist>
                </div>

                <div className="form-field full">
                  <label htmlFor="tx-product">Produto / Ativo</label>
                  <input
                    id="tx-product"
                    type="text"
                    list="product-list"
                    className="input"
                    required
                    placeholder="Ex: Bitcoin, OBTC3 - ORANJEBTC ON, RDB NUBANK (103,5% do CDI)"
                    value={form.product}
                    onChange={(e) => setField('product', e.target.value)}
                  />
                  <datalist id="product-list">
                    {(suggestions?.products || []).map((p) => (
                      <option key={p} value={p} />
                    ))}
                  </datalist>
                </div>

                <div className="form-field">
                  <label htmlFor="tx-asset-type">Classe de Ativo</label>
                  <select
                    id="tx-asset-type"
                    className="select"
                    value={form.asset_type}
                    onChange={(e) => setField('asset_type', e.target.value)}
                  >
                    {ASSET_TYPES.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-field">
                  <label htmlFor="tx-institution">Instituição</label>
                  <input
                    id="tx-institution"
                    type="text"
                    list="institution-list"
                    className="input"
                    required
                    value={form.institution}
                    onChange={(e) => setField('institution', e.target.value)}
                  />
                  <datalist id="institution-list">
                    {(suggestions?.institutions || []).map((i) => (
                      <option key={i} value={i} />
                    ))}
                  </datalist>
                </div>

                <div className="form-field">
                  <label htmlFor="tx-unit-price">Valor Unitário (R$)</label>
                  <input
                    id="tx-unit-price"
                    type="number"
                    step="any"
                    className="input mono"
                    value={form.unit_price}
                    onChange={(e) => setField('unit_price', e.target.value)}
                  />
                </div>

                <div className="form-field">
                  <label htmlFor="tx-quantity">Quantidade</label>
                  <input
                    id="tx-quantity"
                    type="number"
                    step="any"
                    className="input mono"
                    value={form.quantity}
                    onChange={(e) => setField('quantity', e.target.value)}
                  />
                </div>

                <div className="form-field">
                  <label htmlFor="tx-cost">Custos / Taxas (R$)</label>
                  <input
                    id="tx-cost"
                    type="number"
                    step="any"
                    className="input mono"
                    value={form.cost}
                    onChange={(e) => setField('cost', e.target.value)}
                  />
                </div>

                <div className="form-field">
                  <label htmlFor="tx-total-value">Valor Total (R$)</label>
                  <input
                    id="tx-total-value"
                    type="number"
                    step="any"
                    className="input mono"
                    value={form.total_value}
                    onChange={(e) => setField('total_value', e.target.value)}
                  />
                </div>

                <div className="form-field full">
                  <label htmlFor="tx-notes">Observações (opcional)</label>
                  <input
                    id="tx-notes"
                    type="text"
                    className="input"
                    placeholder="Anotação sobre a operação..."
                    value={form.notes}
                    onChange={(e) => setField('notes', e.target.value)}
                  />
                </div>
              </div>
            </div>

            <div className="modal-footer">
              <button type="button" className="btn" onClick={onClose}>
                Cancelar
              </button>
              <button type="submit" className="btn btn-primary" disabled={submitting}>
                {submitting ? 'Salvando...' : isEdit ? 'Salvar Alterações' : 'Adicionar Lançamento'}
              </button>
            </div>
          </form>
        )}
        )}
      </div>
    </div>
  );
}
