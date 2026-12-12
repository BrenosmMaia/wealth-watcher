/**
 * High-level browser authentication and vault unlock/upgrade flows.
 */
import { api } from './api';
import {
  base64ToBytes,
  bytesToBase64,
  createVaultMaterial,
  deriveVaultKeys,
  setVaultKey,
  unwrapDek,
  validateNewSecret,
} from './vaultCrypto';
import { clearPersistedVaultKey, persistVaultKey } from './vaultDeviceStore';

function assertValidSecret(secret) {
  const err = validateNewSecret(secret);
  if (err) throw new Error(err);
}

async function applyDevicePersistence({ userId, dekB64, wrapSecret, rememberDevice }) {
  if (rememberDevice && userId && dekB64 && wrapSecret) {
    await persistVaultKey(userId, dekB64, wrapSecret);
  } else {
    await clearPersistedVaultKey();
  }
}

/** Registers a new email account deriving all vault keys client-side. */
export async function registerWithPassword(
  { email, password, name, inviteCode, rememberDevice = true },
  onStage
) {
  assertValidSecret(password);
  onStage?.('Derivando chave do cofre…');
  const { material, dekB64 } = await createVaultMaterial(password);
  onStage?.('Criando conta criptografada…');
  const res = await api.registerEmail(
    { email, name, invite_code: inviteCode, ...material },
    dekB64
  );
  const { wrap_secret: wrapSecret, ...session } = res;
  setVaultKey(dekB64);
  await applyDevicePersistence({
    userId: session.user_id,
    dekB64,
    wrapSecret,
    rememberDevice,
  });
  return { ...session, vault_unlocked: true };
}

/** Authenticates an email account with client-derived v2 vault keys. */
export async function loginWithPassword({ email, password, rememberDevice = true }, onStage) {
  onStage?.('Consultando parâmetros do cofre…');
  const params = await api.prelogin(email);

  onStage?.('Derivando chave do cofre…');
  const { authKey, kek } = await deriveVaultKeys(
    password,
    base64ToBytes(params.kdf_salt),
    params.kdf_params
  );
  onStage?.('Abrindo cofre…');
  const res = await api.loginEmail({ email, auth_key: bytesToBase64(authKey) });
  const dekBytes = await unwrapDek(kek, res.encrypted_dek);
  const dekB64 = bytesToBase64(dekBytes);
  const { encrypted_dek: _wrapped, wrap_secret: wrapSecret, ...session } = res;
  setVaultKey(dekB64);
  await applyDevicePersistence({
    userId: session.user_id,
    dekB64,
    wrapSecret,
    rememberDevice,
  });
  return { ...session, vault_unlocked: true };
}

/** Unlocks an already-authenticated session whose DEK is absent from tab memory. */
export async function unlockActiveVault(secret, onStage, { rememberDevice = true } = {}) {
  onStage?.('Carregando parâmetros do cofre…');
  const params = await api.getVaultParams();

  onStage?.('Derivando chave do cofre…');
  const { authKey, kek } = await deriveVaultKeys(
    secret,
    base64ToBytes(params.kdf_salt),
    params.kdf_params
  );
  onStage?.('Abrindo cofre…');
  const res = await api.unlockVault({ auth_key: bytesToBase64(authKey) });
  const dekBytes = await unwrapDek(kek, res.encrypted_dek);
  const dekB64 = bytesToBase64(dekBytes);
  setVaultKey(dekB64);
  const session = await api.getAuthMe();
  await applyDevicePersistence({
    userId: session.user_id,
    dekB64,
    wrapSecret: res.wrap_secret,
    rememberDevice,
  });
  return session;
}

/** Completes first-time Google OAuth registration by creating a v2 vault protected by PIN. */
export async function googleSetup({ pin, inviteCode, rememberDevice = true }, onStage) {
  assertValidSecret(pin);
  onStage?.('Derivando chave do cofre…');
  const { material, dekB64 } = await createVaultMaterial(pin);
  onStage?.('Criando cofre criptografado…');
  const res = await api.googleComplete({ invite_code: inviteCode, ...material }, dekB64);
  const { wrap_secret: wrapSecret, ...session } = res;
  setVaultKey(dekB64);
  await applyDevicePersistence({
    userId: session.user_id,
    dekB64,
    wrapSecret,
    rememberDevice,
  });
  return { ...session, vault_unlocked: true };
}

/** Wipes and re-initializes a recently Google-authenticated user's encrypted vault. */
export async function resetGoogleVault({ newPin, confirm, rememberDevice = true }, onStage) {
  assertValidSecret(newPin);
  if (String(confirm || '').trim() !== 'APAGAR') {
    throw new Error('Digite APAGAR para confirmar a exclusão permanente do cofre.');
  }
  onStage?.('Derivando nova chave do cofre…');
  const { material, dekB64 } = await createVaultMaterial(newPin);
  onStage?.('Reiniciando cofre…');
  const res = await api.resetVault({ confirm: 'APAGAR', ...material }, dekB64);
  const { wrap_secret: wrapSecret, ...session } = res;
  setVaultKey(dekB64);
  await applyDevicePersistence({
    userId: session.user_id,
    dekB64,
    wrapSecret,
    rememberDevice,
  });
  return { ...session, vault_unlocked: true };
}
