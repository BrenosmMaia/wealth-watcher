const API_BASE = '/api';

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    let message = `Erro ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) message = data.detail;
    } catch {
      // ignore
    }
    throw new Error(message);
  }
  return res.json();
}

export const api = {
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
    request(`/transactions/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteTransaction: (id) => request(`/transactions/${id}`, { method: 'DELETE' }),

  importKinvo: (file, mode = 'merge') => {
    const form = new FormData();
    form.append('file', file);
    form.append('mode', mode);
    return request('/import/kinvo', {
      method: 'POST',
      body: form,
    });
  },

  resetDefaultSpreadsheet: () => request('/import/reset-default', { method: 'POST' }),

  getRebalance: (newDeposit = 0) =>
    request(`/rebalance?new_deposit=${encodeURIComponent(newDeposit)}`),

  saveRebalanceTargets: (targets) =>
    request('/rebalance/targets', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets }),
    }),

  getIncome: () => request('/income'),

  getPerformance: (period = 'all') => request(`/performance?period=${encodeURIComponent(period)}`),

  getSettings: () => request('/settings'),

  updateSettings: (payload) =>
    request('/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
};
