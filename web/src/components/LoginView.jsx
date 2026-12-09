import {
  AlertTriangle,
  KeyRound,
  LogIn,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  UserPlus,
} from 'lucide-react';
import { useState } from 'react';
import { api } from '../api';

function getGooglePendingCopy(isSetup, confirmReset, busy) {
  const title = isSetup ? 'Finalizar cadastro com Google' : 'Desbloquear cofre criptografado';
  let pinLabel = 'Digite seu PIN / Frase-Cofre';
  if (isSetup) pinLabel = 'Crie seu PIN / Frase-Cofre (mín. 6 caracteres)';
  else if (confirmReset) pinLabel = 'Novo PIN / Frase-Cofre (mín. 6 caracteres)';

  let submitLabel = 'Desbloquear e Entrar';
  if (busy) submitLabel = 'Processando...';
  else if (isSetup) submitLabel = 'Criar Cofre e Entrar';
  else if (confirmReset) submitLabel = 'Apagar Cofre Antigo e Recomeçar';

  const noticeText = confirmReset
    ? 'Atenção: resetar o cofre apaga permanentemente todos os lançamentos criptografados anteriores desta conta.'
    : 'Sua carteira é criptografada com AES-256-GCM usando este PIN. Nem o administrador consegue ler seus dados; se esquecer, só é possível resetar o cofre.';

  return {
    title,
    pinLabel,
    submitLabel,
    noticeText,
    minPinLength: isSetup || confirmReset ? 6 : 1,
    pinAutoComplete: isSetup || confirmReset ? 'new-password' : 'current-password',
    submitClass: confirmReset ? 'btn btn-danger' : 'btn btn-primary',
  };
}

export default function LoginView({
  initialMode = 'login',
  googleEnabled = false,
  pendingGoogle = null,
  onAuthenticated,
}) {
  const [mode, setMode] = useState(initialMode);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [pin, setPin] = useState('');
  const [confirmReset, setConfirmReset] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleGuest = async () => {
    setError('');
    setBusy(true);
    try {
      const session = await api.loginGuest();
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleEmailSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const session =
        mode === 'register'
          ? await api.registerEmail({ email, password, name, invite_code: inviteCode })
          : await api.loginEmail(email, password);
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleGoogleSetup = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const session = await api.googleComplete({ pin, invite_code: inviteCode });
      window.history.replaceState({}, '', '/');
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleGoogleUnlock = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const session = confirmReset ? await api.googleResetVault(pin) : await api.googleUnlock(pin);
      window.history.replaceState({}, '', '/');
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const renderGooglePending = () => {
    const isSetup = pendingGoogle.mode === 'setup';
    const copy = getGooglePendingCopy(isSetup, confirmReset, busy);

    return (
      <form
        onSubmit={isSetup ? handleGoogleSetup : handleGoogleUnlock}
        style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
      >
        <div
          style={{
            padding: 12,
            borderRadius: 10,
            background: 'var(--bg-surface-elevated)',
            border: '1px solid var(--border-subtle)',
            fontSize: 13,
          }}
        >
          <div style={{ fontWeight: 700 }}>{copy.title}</div>
          <div className="text-muted" style={{ marginTop: 4 }}>
            Conta Google: <strong>{pendingGoogle.email}</strong>
          </div>
        </div>

        {isSetup && pendingGoogle.requires_invite && (
          <div className="form-field">
            <label htmlFor="google-invite-code">Código de Convite</label>
            <input
              id="google-invite-code"
              type="text"
              className="input mono"
              required
              placeholder="XXX-XXX"
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
            />
          </div>
        )}

        <div className="form-field">
          <label htmlFor="google-vault-pin">{copy.pinLabel}</label>
          <input
            id="google-vault-pin"
            type="password"
            className="input"
            required
            minLength={copy.minPinLength}
            autoComplete={copy.pinAutoComplete}
            placeholder="Sua chave secreta do cofre"
            value={pin}
            onChange={(e) => setPin(e.target.value)}
          />
        </div>

        <div className="zk-notice">
          <ShieldCheck size={16} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>{copy.noticeText}</span>
        </div>

        {error && (
          <div className="login-error">
            <AlertTriangle size={15} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
        )}

        <button type="submit" className={copy.submitClass} disabled={busy}>
          <KeyRound size={15} />
          {copy.submitLabel}
        </button>

        {!isSetup && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => {
              setConfirmReset((v) => !v);
              setError('');
            }}
          >
            {confirmReset ? 'Voltar para desbloqueio normal' : 'Esqueci meu PIN — resetar cofre'}
          </button>
        )}
      </form>
    );
  };

  return (
    <div className="login-shell">
      <div className="login-card">
        <div className="login-brand">
          <div className="brand-icon">
            <TrendingUp size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className="brand-title" style={{ fontSize: '1.25rem' }}>
              Wealth Watcher
            </div>
            <div className="brand-sub">Carteira Inteligente · Cofre Zero-Knowledge</div>
          </div>
        </div>

        {pendingGoogle ? (
          renderGooglePending()
        ) : (
          <>
            <div
              className="segmented"
              style={{ width: '100%', display: 'grid', gridTemplateColumns: '1fr 1fr' }}
            >
              <button
                type="button"
                className={mode === 'login' ? 'active' : ''}
                onClick={() => {
                  setMode('login');
                  setError('');
                }}
              >
                <LogIn size={14} style={{ marginRight: 6 }} />
                Entrar com e-mail
              </button>
              <button
                type="button"
                className={mode === 'register' ? 'active' : ''}
                onClick={() => {
                  setMode('register');
                  setError('');
                }}
              >
                <UserPlus size={14} style={{ marginRight: 6 }} />
                Criar conta
              </button>
            </div>

            <form
              onSubmit={handleEmailSubmit}
              style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
            >
              {mode === 'register' && (
                <div className="form-field">
                  <label htmlFor="auth-name">Nome</label>
                  <input
                    id="auth-name"
                    type="text"
                    className="input"
                    placeholder="Como prefere ser chamado"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                </div>
              )}

              <div className="form-field">
                <label htmlFor="auth-email">E-mail</label>
                <input
                  id="auth-email"
                  type="email"
                  className="input"
                  required
                  autoComplete="email"
                  placeholder="voce@exemplo.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>

              <div className="form-field">
                <label htmlFor="auth-password">
                  {mode === 'register' ? 'Senha (mín. 8 caracteres)' : 'Senha'}
                </label>
                <input
                  id="auth-password"
                  type="password"
                  className="input"
                  required
                  minLength={mode === 'register' ? 8 : 1}
                  autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                  placeholder="••••••••"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>

              {mode === 'register' && (
                <>
                  <div className="form-field">
                    <label htmlFor="auth-invite">Código de Convite</label>
                    <input
                      id="auth-invite"
                      type="text"
                      className="input mono"
                      placeholder="XXX-XXX"
                      value={inviteCode}
                      onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
                    />
                  </div>

                  <div className="zk-notice">
                    <ShieldCheck size={16} style={{ flexShrink: 0, marginTop: 1 }} />
                    <span>
                      Sua carteira é criptografada com sua senha antes de ir para o banco. Se
                      esquecer a senha, não é possível recuperar os dados — apenas recomeçar do
                      zero.
                    </span>
                  </div>
                </>
              )}

              {error && (
                <div className="login-error">
                  <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                  <span>{error}</span>
                </div>
              )}

              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy
                  ? 'Aguarde...'
                  : mode === 'register'
                    ? 'Criar conta criptografada'
                    : 'Entrar com e-mail'}
              </button>
            </form>

            <div className="login-divider">
              <span>ou</span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <button
                type="button"
                className="btn"
                disabled={!googleEnabled || busy}
                title={
                  googleEnabled
                    ? 'Entrar com sua conta Google'
                    : 'Login com Google não configurado neste servidor'
                }
                onClick={() => {
                  window.location.href = '/api/auth/google/start';
                }}
              >
                <span>Entrar com Google</span>
                {!googleEnabled && (
                  <span className="text-muted" style={{ fontSize: 11, marginLeft: 6 }}>
                    (indisponível)
                  </span>
                )}
              </button>

              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={handleGuest}
                style={{ border: '1px dashed var(--border)' }}
              >
                <Sparkles size={15} color="var(--accent)" />
                <span>Entrar como convidado (carteira demonstração)</span>
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
