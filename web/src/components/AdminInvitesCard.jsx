import { Ban, Copy, KeyRound, Plus } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { api } from '../api';

export default function AdminInvitesCard({ notify }) {
  const [invites, setInvites] = useState([]);
  const [maxUses, setMaxUses] = useState(1);
  const [note, setNote] = useState('');
  const [creating, setCreating] = useState(false);

  const loadInvites = useCallback(async () => {
    try {
      const data = await api.listInvites();
      setInvites(data);
    } catch (err) {
      notify(err.message, 'error');
    }
  }, [notify]);

  useEffect(() => {
    loadInvites();
  }, [loadInvites]);

  const handleCreate = async (e) => {
    e.preventDefault();
    setCreating(true);
    try {
      const created = await api.createInvite({ max_uses: Number(maxUses) || 1, note });
      setNote('');
      await loadInvites();
      notify(`Código ${created.code} gerado!`, 'success');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (code) => {
    try {
      await api.revokeInvite(code);
      await loadInvites();
      notify(`Código ${code} revogado`, 'success');
    } catch (err) {
      notify(err.message, 'error');
    }
  };

  const handleCopy = async (code) => {
    try {
      await navigator.clipboard.writeText(code);
      notify(`Código ${code} copiado!`, 'success');
    } catch {
      notify('Não foi possível copiar o código', 'error');
    }
  };

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={17} color="var(--accent)" />
            Códigos de Convite (Admin)
          </div>
          <div className="card-subtitle">
            Gere códigos XXX-XXX para convidar amigos a criarem conta no Wealth Watcher
          </div>
        </div>
      </div>

      <form
        onSubmit={handleCreate}
        style={{
          display: 'flex',
          gap: 10,
          flexWrap: 'wrap',
          alignItems: 'flex-end',
          marginBottom: 14,
        }}
      >
        <div className="form-field" style={{ width: 110 }}>
          <label htmlFor="invite-max-uses">Usos</label>
          <input
            id="invite-max-uses"
            type="number"
            min="1"
            max="100"
            className="input mono"
            value={maxUses}
            onChange={(e) => setMaxUses(e.target.value)}
          />
        </div>
        <div className="form-field" style={{ flex: 1, minWidth: 180 }}>
          <label htmlFor="invite-note">Observação (opcional)</label>
          <input
            id="invite-note"
            type="text"
            className="input"
            placeholder="Ex.: João, grupo de amigos"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
        <button type="submit" className="btn btn-primary" disabled={creating}>
          <Plus size={15} />
          {creating ? 'Gerando...' : 'Gerar código'}
        </button>
      </form>

      {invites.length === 0 ? (
        <div className="text-muted" style={{ fontSize: 13 }}>
          Nenhum código de convite criado ainda.
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Código</th>
                <th>Usos</th>
                <th>Observação</th>
                <th>Status</th>
                <th className="num">Ações</th>
              </tr>
            </thead>
            <tbody>
              {invites.map((inv) => {
                const exhausted = inv.uses_count >= inv.max_uses;
                const active = !inv.revoked && !exhausted;
                return (
                  <tr key={inv.code}>
                    <td className="mono" style={{ fontWeight: 700 }}>
                      {inv.code}
                    </td>
                    <td className="mono">
                      {inv.uses_count} / {inv.max_uses}
                    </td>
                    <td className="text-muted">{inv.note || '—'}</td>
                    <td>
                      <span
                        className={`pill ${active ? 'pill-pos' : 'pill-neg'}`}
                        style={{ fontSize: 11 }}
                      >
                        {inv.revoked ? 'Revogado' : exhausted ? 'Esgotado' : 'Ativo'}
                      </span>
                    </td>
                    <td className="num">
                      <div style={{ display: 'inline-flex', gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          onClick={() => handleCopy(inv.code)}
                          title="Copiar código"
                        >
                          <Copy size={13} />
                        </button>
                        {!inv.revoked && (
                          <button
                            type="button"
                            className="btn btn-sm btn-ghost"
                            onClick={() => handleRevoke(inv.code)}
                            title="Revogar código"
                          >
                            <Ban size={13} />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
