/**
 * High-level browser authentication and vault unlock/upgrade flows.
 */
import { api } from './api';
import {
  base64ToBytes,
  bytesToBase64,
  createVaultMaterial,
  deriveVaultKeys,
  materialForExistingDek,
  setVaultKey,
  unwrapDek,
  validateNewSecret,
} from './vaultCrypto';

function assertValidSecret(secret) {
  const err = validateNewSecret(secret);
  if (err) throw new Error(err);
}

/** Registers a new email account deriving all vault keys client-side. */
export async function registerWithPassword({ email, password, name, inviteCode }, onStage) {
  assertValidSecret(password);
  onStage?.('Derivando chave do cofre…');
  const { material, dekB64 } = await createVaultMaterial(password);
  onStage?.('Criando conta criptografada…');
  const session = await api.registerEmail(
    { email, name, invite_code: inviteCode, ...material },
    dekB64
  );
  setVaultKey(dekB64);
  return { ...session, vault_unlocked: true };
}

/** Authenticates an email account (handles both v2 client-derived and one-time v1 upgrade). */
export async function loginWithPassword({ email, password }, onStage) {
  onStage?.('Consultando parâmetros do cofre…');
  const params = await api.prelogin(email);

  if (params.vault_version === 1) {
    onStage?.('Autenticando e atualizando cofre…');
    const res = await api.loginEmail({ email, legacy_password: password });
    const dekBytes = base64ToBytes(res.legacy_dek);
    onStage?.('Derivando chave do cofre…');
    const material = await materialForExistingDek(password, dekBytes);
    const upgraded = await api.upgradeVault(material, res.legacy_dek);
    setVaultKey(res.legacy_dek);
    return { ...upgraded, vault_unlocked: true };
  }

  onStage?.('Derivando chave do cofre…');
  const { authKey, kek } = await deriveVaultKeys(
    password,
    base64ToBytes(params.kdf_salt),
    params.kdf_params
  );
  onStage?.('Abrindo cofre…');
  const res = await api.loginEmail({ email, auth_key: bytesToBase64(authKey) });
  const dekBytes = await unwrapDek(kek, res.encrypted_dek);
  setVaultKey(bytesToBase64(dekBytes));
  const { encrypted_dek: _wrapped, ...session } = res;
  return { ...session, vault_unlocked: true };
}

/** Unlocks an already-authenticated session whose DEK is absent from tab memory. */
export async function unlockActiveVault(secret, onStage) {
  onStage?.('Carregando parâmetros do cofre…');
  const params = await api.getVaultParams();

  if (params.vault_version === 1) {
    onStage?.('Atualizando cofre para chave local…');
    const res = await api.unlockVault({ legacy_secret: secret });
    const dekBytes = base64ToBytes(res.legacy_dek);
    onStage?.('Derivando chave do cofre…');
    const material = await materialForExistingDek(secret, dekBytes);
    const upgraded = await api.upgradeVault(material, res.legacy_dek);
    setVaultKey(res.legacy_dek);
    return { ...upgraded, vault_unlocked: true };
  }

  onStage?.('Derivando chave do cofre…');
  const { authKey, kek } = await deriveVaultKeys(
    secret,
    base64ToBytes(params.kdf_salt),
    params.kdf_params
  );
  onStage?.('Abrindo cofre…');
  const res = await api.unlockVault({ auth_key: bytesToBase64(authKey) });
  const dekBytes = await unwrapDek(kek, res.encrypted_dek);
  setVaultKey(bytesToBase64(dekBytes));
  return api.getAuthMe();
}

/** Completes first-time Google OAuth registration by creating a v2 vault protected by PIN. */
export async function googleSetup({ pin, inviteCode }, onStage) {
  assertValidSecret(pin);
  onStage?.('Derivando chave do cofre…');
  const { material, dekB64 } = await createVaultMaterial(pin);
  onStage?.('Criando cofre criptografado…');
  const session = await api.googleComplete({ invite_code: inviteCode, ...material }, dekB64);
  setVaultKey(dekB64);
  return { ...session, vault_unlocked: true };
}

/** Wipes and re-initializes a recently Google-authenticated user's encrypted vault. */
export async function resetGoogleVault({ newPin, confirm }, onStage) {
  assertValidSecret(newPin);
  if (String(confirm || '').trim() !== 'APAGAR') {
    throw new Error('Digite APAGAR para confirmar a exclusão permanente do cofre.');
  }
  onStage?.('Derivando nova chave do cofre…');
  const { material, dekB64 } = await createVaultMaterial(newPin);
  onStage?.('Reiniciando cofre…');
  const session = await api.resetVault({ confirm: 'APAGAR', ...material }, dekB64);
  setVaultKey(dekB64);
  return { ...session, vault_unlocked: true };
}
