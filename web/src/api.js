import { broadcastVaultLogout, clearVaultKey, getVaultKey } from './vaultCrypto';
import { clearPersistedVaultKey } from './vaultDeviceStore';

const API_BASE = '/api';

function buildHeaders(extraHeaders = {}) {
  const headers = {
    'X-Requested-With': 'WealthWatcher',
  };
  const vaultKey = getVaultKey();
  if (vaultKey) {
    headers['X-Vault-Key'] = vaultKey;
  }
  return {
    ...headers,
    ...extraHeaders,
  };
}

async function parseErrorResponse(res, fallbackMessage) {
  let message = fallbackMessage;
  let details = null;
  let code = null;
  try {
    const data = await res.json();
    if (data?.detail) {
      if (typeof data.detail === 'string') {
        message = data.detail;
      } else if (typeof data.detail === 'object') {
        message = data.detail.message || message;
        details = data.detail.errors || null;
        code = data.detail.code || null;
      }
    }
  } catch {
    // ignore JSON parse errors on non-JSON error responses
  }
  if (res.status === 401 && code === 'vault_locked') {
    clearVaultKey();
    clearPersistedVaultKey();
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('ww:vault-locked'));
    }
  }
  const err = new Error(message);
  err.status = res.status;
  err.code = code;
  err.details = details;
  return err;
}

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'same-origin',
    ...options,
    headers: buildHeaders(options.headers),
  });
  if (!res.ok) {
    throw await parseErrorResponse(res, `Erro ${res.status}`);
  }
  return res.json();
}

export const api = {
  getAuthMe: () => request('/auth/me'),

  loginGuest: () => {
    clearVaultKey();
    clearPersistedVaultKey();
    return request('/auth/guest', { method: 'POST' });
  },

  prelogin: (email) =>
    request('/auth/prelogin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    }),

  registerEmail: (payload, vaultKey) =>
    request('/auth/register', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(vaultKey ? { 'X-Vault-Key': vaultKey } : {}),
      },
      body: JSON.stringify(payload),
    }),

  loginEmail: (payload) =>
    request('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getVaultParams: () => request('/auth/vault/params'),

  unlockVault: (payload) =>
    request('/auth/vault/unlock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getVaultWrapSecret: () => request('/auth/vault/wrap-secret'),

  resetVault: (payload, vaultKey) =>
    request('/auth/vault/reset', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(vaultKey ? { 'X-Vault-Key': vaultKey } : {}),
      },
      body: JSON.stringify(payload),
    }),

  logout: async () => {
    try {
      return await request('/auth/logout', { method: 'POST' });
    } finally {
      clearVaultKey();
      await clearPersistedVaultKey();
      broadcastVaultLogout();
    }
  },

  googleComplete: (payload, vaultKey) =>
    request('/auth/google/complete', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(vaultKey ? { 'X-Vault-Key': vaultKey } : {}),
      },
      body: JSON.stringify(payload),
    }),

  listInvites: () => request('/auth/invites'),

  createInvite: ({ max_uses = 1, note = '' }) =>
    request('/auth/invites', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ max_uses, note }),
    }),

  revokeInvite: (code) =>
    request(`/auth/invites/${encodeURIComponent(code)}`, { method: 'DELETE' }),

  getDashboard: () => request('/dashboard'),

  getPositions: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v));
    });
    const query = qs.toString();
    return request(`/positions${query ? `?${query}` : ''}`);
  },

  getPositionDetail: (product) =>
    request(`/positions/detail?product=${encodeURIComponent(product)}`),

  renameAsset: (product, newName) =>
    request('/positions/rename', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ product, new_name: newName }),
    }),

  setPriceOverride: (product, price) =>
    request('/prices', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ product, price }),
    }),

  deletePriceOverride: (product) =>
    request(`/prices?product=${encodeURIComponent(product)}`, {
      method: 'DELETE',
    }),

  syncMarketPrices: () => request('/prices/sync', { method: 'POST' }),

  lookupMarketQuote: (symbol, assetType = '') =>
    request(
      `/prices/lookup?symbol=${encodeURIComponent(symbol)}&asset_type=${encodeURIComponent(assetType)}`
    ),

  searchMarketAssets: (q, assetType = '') =>
    request(
      `/prices/search?q=${encodeURIComponent(q)}&asset_type=${encodeURIComponent(assetType)}`
    ),

  registerValidatedAsset: (payload) =>
    request('/assets/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getTransactions: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== 'all') qs.set(k, String(v));
    });
    const query = qs.toString();
    return request(`/transactions${query ? `?${query}` : ''}`);
  },

  createTransaction: (payload) =>
    request('/transactions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  updateTransaction: (id, payload) =>
    request(`/transactions/${encodeURIComponent(id)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteTransaction: (id) =>
    request(`/transactions/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  exportTransactionsCsv: async () => {
    const res = await fetch(`${API_BASE}/transactions/export`, {
      credentials: 'same-origin',
      headers: buildHeaders(),
    });
    if (!res.ok) {
      throw await parseErrorResponse(res, `Erro ${res.status} ao exportar CSV`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'wealth-watcher-extrato.csv';
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },

  importSpreadsheet: (file, template = 'wealth_watcher', mode = 'merge') => {
    const form = new FormData();
    form.append('file', file);
    form.append('template', template);
    form.append('mode', mode);
    return request('/import/spreadsheet', {
      method: 'POST',
      body: form,
    });
  },

  importKinvo: (file, mode = 'merge') => {
    const form = new FormData();
    form.append('file', file);
    form.append('mode', mode);
    return request('/import/kinvo', {
      method: 'POST',
      body: form,
    });
  },

  getRebalance: (newDeposit = 0) =>
    request(`/rebalance?new_deposit=${encodeURIComponent(newDeposit)}`),

  saveRebalanceTargets: (targets) =>
    request('/rebalance/targets', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets }),
    }),

  getIncome: () => request('/income'),

  getPerformance: (period = 'all', { dateFrom = '', dateTo = '' } = {}) => {
    const qs = new URLSearchParams({ period });
    if (dateFrom) qs.set('date_from', dateFrom);
    if (dateTo) qs.set('date_to', dateTo);
    return request(`/performance?${qs.toString()}`);
  },

  getSettings: () => request('/settings'),

  updateSettings: (payload) =>
    request('/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  lookupSimulatorPrice: ({ assetKind, purchaseDate, symbol = '', currencyCode = '' }) => {
    const qs = new URLSearchParams({
      asset_kind: assetKind,
      purchase_date: purchaseDate,
    });
    if (symbol) qs.set('symbol', symbol);
    if (currencyCode) qs.set('currency_code', currencyCode);
    return request(`/simulator/price?${qs.toString()}`);
  },

  runSimulation: (payload) =>
    request('/simulator/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  runPortfolioSimulation: (payload) =>
    request('/simulator/portfolio', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getAssetReturnHistory: (product) =>
    request(`/simulator/asset-history?product=${encodeURIComponent(product)}`),

  getMacroScenario: (forceRefresh = false) =>
    request(`/macro/scenario${forceRefresh ? '?force_refresh=true' : ''}`),
};
