import {
  AlertTriangle,
  KeyRound,
  LogIn,
  LogOut,
  ShieldCheck,
  Sparkles,
  UserPlus,
} from 'lucide-react';
import { useState } from 'react';
import { api } from '../api';
import {
  googleSetup,
  loginWithPassword,
  registerWithPassword,
  resetGoogleVault,
  unlockActiveVault,
} from '../vaultAuth';

function RememberDeviceCheckbox({ id, checked, onChange, disabled }) {
  return (
    <div className="remember-device-check">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <label htmlFor={id}>Manter-se conectado neste dispositivo</label>
    </div>
  );
}

function GoogleSetupForm({ pendingGoogle, onAuthenticated }) {
  const [inviteCode, setInviteCode] = useState('');
  const [pin, setPin] = useState('');
  const [rememberDevice, setRememberDevice] = useState(true);
  const [stageMsg, setStageMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const session = await googleSetup({ pin, inviteCode, rememberDevice }, setStageMsg);
      window.history.replaceState({}, '', '/');
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      setStageMsg('');
    }
  };

  return (
    <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div
        style={{
          padding: 12,
          borderRadius: 10,
          background: 'var(--bg-surface-elevated)',
          border: '1px solid var(--border-subtle)',
          fontSize: 13,
        }}
      >
        <div style={{ fontWeight: 700 }}>Finalizar cadastro com Google</div>
        <div className="text-muted" style={{ marginTop: 4 }}>
          Conta Google: <strong>{pendingGoogle.email}</strong>
        </div>
      </div>

      {pendingGoogle.requires_invite && (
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
        <label htmlFor="google-setup-pin">
          Crie seu PIN / Frase-Cofre (mín. 8 caracteres ou 10 dígitos)
        </label>
        <input
          id="google-setup-pin"
          type="password"
          className="input"
          required
          minLength={8}
          autoComplete="new-password"
          placeholder="Sua chave secreta do cofre"
          value={pin}
          onChange={(e) => setPin(e.target.value)}
        />
      </div>

      <RememberDeviceCheckbox
        id="google-setup-remember"
        checked={rememberDevice}
        onChange={setRememberDevice}
        disabled={busy}
      />

      <div className="zk-notice">
        <ShieldCheck size={16} style={{ flexShrink: 0, marginTop: 1 }} />
        <span>
          Sua chave é derivada localmente no navegador com Argon2id. O servidor nunca recebe seu PIN
          — se esquecer, só é possível resetar o cofre após novo login no Google.
        </span>
      </div>

      {error && (
        <div className="login-error">
          <AlertTriangle size={15} style={{ flexShrink: 0 }} />
          <span>{error}</span>
        </div>
      )}

      <button type="submit" className="btn btn-primary" disabled={busy}>
        <KeyRound size={15} />
        {busy ? stageMsg || 'Processando...' : 'Criar Cofre e Entrar'}
      </button>
    </form>
  );
}

function UnlockVaultForm({ lockedSession, onAuthenticated, onLogout }) {
  const isGoogle = lockedSession.auth_provider === 'google';
  const [secret, setSecret] = useState('');
  const [rememberDevice, setRememberDevice] = useState(true);
  const [confirmReset, setConfirmReset] = useState(false);
  const [resetConfirmText, setResetConfirmText] = useState('');
  const [stageMsg, setStageMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  let secretLabel = 'Digite sua senha para abrir o cofre';
  if (isGoogle && confirmReset) {
    secretLabel = 'Novo PIN / Frase-Cofre (mín. 8 caracteres ou 10 dígitos)';
  } else if (isGoogle) {
    secretLabel = 'Digite seu PIN / Frase-Cofre';
  }

  let submitLabel = 'Desbloquear e Entrar';
  if (busy) submitLabel = stageMsg || 'Derivando chave do cofre…';
  else if (confirmReset) submitLabel = 'Apagar Cofre Antigo e Recomeçar';

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const session = confirmReset
        ? await resetGoogleVault(
            { newPin: secret, confirm: resetConfirmText, rememberDevice },
            setStageMsg
          )
        : await unlockActiveVault(secret, setStageMsg, { rememberDevice });
      window.history.replaceState({}, '', '/');
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      setStageMsg('');
    }
  };

  return (
    <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div
        style={{
          padding: 12,
          borderRadius: 10,
          background: 'var(--bg-surface-elevated)',
          border: '1px solid var(--border-subtle)',
          fontSize: 13,
        }}
      >
        <div style={{ fontWeight: 700 }}>Desbloquear cofre criptografado</div>
        <div className="text-muted" style={{ marginTop: 4 }}>
          Sessão ativa: <strong>{lockedSession.email}</strong>
        </div>
      </div>

      <div className="form-field">
        <label htmlFor="unlock-vault-secret">{secretLabel}</label>
        <input
          id="unlock-vault-secret"
          type="password"
          className="input"
          required
          minLength={confirmReset ? 8 : 1}
          autoComplete={confirmReset ? 'new-password' : 'current-password'}
          placeholder={isGoogle ? 'Sua chave secreta do cofre' : '••••••••'}
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      </div>

      {isGoogle && confirmReset && (
        <div className="form-field">
          <label htmlFor="reset-confirm-word">Digite APAGAR para confirmar</label>
          <input
            id="reset-confirm-word"
            type="text"
            className="input mono"
            required
            placeholder="APAGAR"
            value={resetConfirmText}
            onChange={(e) => setResetConfirmText(e.target.value)}
          />
        </div>
      )}

      <RememberDeviceCheckbox
        id="unlock-vault-remember"
        checked={rememberDevice}
        onChange={setRememberDevice}
        disabled={busy}
      />

      <div className="zk-notice">
        <ShieldCheck size={16} style={{ flexShrink: 0, marginTop: 1 }} />
        <span>
          {confirmReset
            ? 'Atenção: resetar o cofre apaga permanentemente todos os lançamentos anteriores desta conta. Disponível apenas nos primeiros 15 minutos após entrar com o Google.'
            : 'Com "Manter-se conectado" ativado, o cofre reabre automaticamente neste navegador via chave não-extraível vinculada à sua sessão — e é apagada ao sair. Desmarque em dispositivos compartilhados.'}
        </span>
      </div>

      {error && (
        <div className="login-error">
          <AlertTriangle size={15} style={{ flexShrink: 0 }} />
          <span>{error}</span>
        </div>
      )}

      <button
        type="submit"
        className={confirmReset ? 'btn btn-danger' : 'btn btn-primary'}
        disabled={busy}
      >
        <KeyRound size={15} />
        {submitLabel}
      </button>

      {isGoogle && (
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={busy}
          onClick={() => {
            setConfirmReset((v) => !v);
            setResetConfirmText('');
            setError('');
          }}
        >
          {confirmReset ? 'Voltar para desbloqueio normal' : 'Esqueci meu PIN — resetar cofre'}
        </button>
      )}

      <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={onLogout}>
        <LogOut size={14} />
        <span>Sair desta conta</span>
      </button>
    </form>
  );
}

function EmailAuthSection({ initialMode, googleEnabled, onAuthenticated }) {
  const [mode, setMode] = useState(initialMode);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [rememberDevice, setRememberDevice] = useState(true);
  const [stageMsg, setStageMsg] = useState('');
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
          ? await registerWithPassword(
              { email, password, name, inviteCode, rememberDevice },
              setStageMsg
            )
          : await loginWithPassword({ email, password, rememberDevice }, setStageMsg);
      onAuthenticated(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      setStageMsg('');
    }
  };

  return (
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
            {mode === 'register' ? 'Senha (mín. 8 caracteres ou 10 dígitos)' : 'Senha'}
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
                Sua chave é derivada localmente no navegador com Argon2id e o servidor nunca recebe
                sua senha. Se esquecer a senha, não é possível recuperar os dados — apenas criar
                outra conta.
              </span>
            </div>
          </>
        )}

        <RememberDeviceCheckbox
          id="auth-remember-device"
          checked={rememberDevice}
          onChange={setRememberDevice}
          disabled={busy}
        />

        {error && (
          <div className="login-error">
            <AlertTriangle size={15} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
        )}

        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy
            ? stageMsg || 'Aguarde...'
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
          title={googleEnabled ? 'Entrar com sua conta Google' : 'Login com Google em breve'}
          onClick={() => {
            window.location.href = '/api/auth/google/start';
          }}
        >
          <span>Entrar com Google</span>
          {!googleEnabled && (
            <span className="text-muted" style={{ fontSize: 11, marginLeft: 6 }}>
              (em breve)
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
  );
}

export default function LoginView({
  initialMode = 'login',
  googleEnabled = false,
  pendingGoogle = null,
  lockedSession = null,
  onAuthenticated,
  onLogout,
}) {
  let content = (
    <EmailAuthSection
      initialMode={initialMode}
      googleEnabled={googleEnabled}
      onAuthenticated={onAuthenticated}
    />
  );
  if (lockedSession) {
    content = (
      <UnlockVaultForm
        lockedSession={lockedSession}
        onAuthenticated={onAuthenticated}
        onLogout={onLogout}
      />
    );
  } else if (pendingGoogle?.mode === 'setup') {
    content = <GoogleSetupForm pendingGoogle={pendingGoogle} onAuthenticated={onAuthenticated} />;
  }

  return (
    <div className="login-shell">
      <div className="login-card">
        <div className="login-brand">
          <img
            src="/logo.svg"
            alt="Wealth Watcher"
            width={44}
            height={44}
            style={{ borderRadius: 11, flexShrink: 0 }}
          />
          <div>
            <div className="brand-title" style={{ fontSize: '1.25rem' }}>
              Wealth Watcher
            </div>
            <div className="brand-sub">Carteira Inteligente · Privacidade Total</div>
          </div>
        </div>
        {content}
      </div>
    </div>
  );
}
