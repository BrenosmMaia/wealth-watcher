export function formatBRL(value, hideValues = false) {
  if (hideValues) return 'R$ •••••';
  const num = Number(value || 0);
  return num.toLocaleString('pt-BR', {
    style: 'currency',
    currency: 'BRL',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function formatSignedBRL(value, hideValues = false) {
  if (hideValues) return 'R$ •••••';
  const num = Number(value || 0);
  const sign = num > 0 ? '+' : '';
  return `${sign}${formatBRL(num, false)}`;
}

export function formatCompactBRL(value, hideValues = false) {
  if (hideValues) return '•••';
  const num = Number(value || 0);
  const abs = Math.abs(num);
  if (abs >= 1_000_000) return `R$ ${(num / 1_000_000).toFixed(1)}M`;
  if (abs >= 1_000) return `R$ ${(num / 1_000).toFixed(0)}k`;
  return `R$ ${num.toFixed(0)}`;
}

export function formatPct(value, showSign = false) {
  const num = Number(value || 0);
  const sign = showSign && num > 0 ? '+' : '';
  return `${sign}${num.toLocaleString('pt-BR', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}%`;
}

export function formatQty(value, assetType = '') {
  const num = Number(value || 0);
  if (num === 0) return '0';
  const type = String(assetType || '').toLowerCase();
  if (type.includes('cripto')) {
    return num.toLocaleString('pt-BR', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 6,
    });
  }
  if (Number.isInteger(num) || Math.abs(num - Math.round(num)) < 1e-6) {
    return Math.round(num).toLocaleString('pt-BR');
  }
  return num.toLocaleString('pt-BR', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  });
}

export function formatDateBR(isoDate) {
  if (!isoDate) return '—';
  const parts = String(isoDate).slice(0, 10).split('-');
  if (parts.length !== 3) return isoDate;
  return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

export function formatDateTimeBR(isoStr) {
  if (!isoStr) return 'Nunca sincronizado';
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  return d.toLocaleString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function getOperationBadgeClass(operation = '') {
  const op = operation.toLowerCase();
  if (op.includes('desdobramento') || op.includes('grupamento')) return 'badge-split';
  if (op.includes('dividendo') || op.includes('jcp') || op.includes('rendimento')) {
    return 'badge-dividend';
  }
  if (op.includes('resgate') || op.includes('venda')) return 'badge-sell';
  return 'badge-buy';
}
