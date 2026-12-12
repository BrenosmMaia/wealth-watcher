/**
 * Client-side vault cryptography (vault v2 protocol).
 *
 * The password / PIN never leaves the browser: it is stretched with Argon2id (WebAssembly)
 * and split with HKDF-SHA256 into an `auth_key` (sent to the server, which stores only its
 * SHA-256) and a `kek` that wraps the random data-encryption key (DEK) with AES-256-GCM.
 */
import { argon2id } from 'hash-wasm';

export const VAULT_KEY_STORAGE = 'ww_vault_key';
const VAULT_SYNC_CHANNEL = 'ww_vault_sync';

export const DEFAULT_KDF_PARAMS = Object.freeze({ alg: 'argon2id', m: 65536, t: 3, p: 1 });

const INFO_AUTH = 'ww:v2:auth';
const INFO_KEK = 'ww:v2:kek';
const INFO_CHECK = 'ww:v2:check';
const AAD_DEK = 'ww:v2:dek';

const SALT_BYTES = 16;
const DEK_BYTES = 32;
const NONCE_BYTES = 12;

const encoder = new TextEncoder();

// ---------------------------------------------------------------------------
// Encoding helpers
// ---------------------------------------------------------------------------

/** Encodes bytes as standard base64 with padding. */
export function bytesToBase64(bytes) {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = '';
  for (let i = 0; i < view.length; i += 1) binary += String.fromCharCode(view[i]);
  return btoa(binary);
}

/** Decodes standard base64 (padding optional) into bytes. */
export function base64ToBytes(b64) {
  const binary = atob(String(b64 || ''));
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i);
  return out;
}

/** Encodes bytes as lowercase hex. */
export function bytesToHex(bytes) {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  return Array.from(view, (b) => b.toString(16).padStart(2, '0')).join('');
}

/** Returns `length` cryptographically random bytes. */
export function randomBytes(length) {
  const out = new Uint8Array(length);
  crypto.getRandomValues(out);
  return out;
}

// ---------------------------------------------------------------------------
// Primitives
// ---------------------------------------------------------------------------

/** HKDF-SHA256 with an empty salt, returning `length` bytes. */
export async function hkdfSha256(ikm, info, length = 32) {
  const baseKey = await crypto.subtle.importKey('raw', ikm, 'HKDF', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits(
    { name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: encoder.encode(info) },
    baseKey,
    length * 8
  );
  return new Uint8Array(bits);
}

function normalizeParams(params) {
  const merged = { ...DEFAULT_KDF_PARAMS, ...(params || {}) };
  if (merged.alg !== 'argon2id') {
    throw new Error('Algoritmo de derivação de chave não suportado.');
  }
  return { alg: 'argon2id', m: Number(merged.m), t: Number(merged.t), p: Number(merged.p) };
}

async function importAesKey(rawKey, usages) {
  return crypto.subtle.importKey('raw', rawKey, { name: 'AES-GCM' }, false, usages);
}

async function deriveMasterInWorker(passwordBytes, saltBytes, { m, t, p }) {
  return new Promise((resolve, reject) => {
    let worker;
    try {
      worker = new Worker(new URL('./vaultCrypto.worker.js', import.meta.url), {
        type: 'module',
      });
    } catch (err) {
      reject(err);
      return;
    }
    const cleanup = () => {
      worker.terminate();
    };
    worker.addEventListener('message', (event) => {
      cleanup();
      if (event.data?.ok && event.data.master) {
        resolve(new Uint8Array(event.data.master));
      } else {
        reject(new Error(event.data?.error || 'Falha na derivação de chave.'));
      }
    });
    worker.addEventListener('error', (event) => {
      cleanup();
      reject(new Error(event?.message || 'Erro no worker de criptografia.'));
    });
    const pwdCopy = new Uint8Array(passwordBytes);
    const saltCopy = new Uint8Array(saltBytes);
    worker.postMessage({ passwordBytes: pwdCopy.buffer, saltBytes: saltCopy.buffer, m, t, p }, [
      pwdCopy.buffer,
      saltCopy.buffer,
    ]);
  });
}

async function computeArgon2Master(secret, saltBytes, params) {
  const passwordBytes = encoder.encode(secret);
  try {
    if (typeof Worker !== 'undefined') {
      try {
        return await deriveMasterInWorker(passwordBytes, saltBytes, params);
      } catch {
        // Fall back to main-thread WASM if Worker instantiation is blocked
      }
    }
    return await argon2id({
      password: passwordBytes,
      salt: saltBytes,
      parallelism: params.p,
      iterations: params.t,
      memorySize: params.m,
      hashLength: 32,
      outputType: 'binary',
    });
  } finally {
    passwordBytes.fill(0);
  }
}

/**
 * Derives the vault keys from a secret.
 *
 * @param {string} secret Password or PIN typed by the user.
 * @param {Uint8Array} saltBytes 16-byte KDF salt.
 * @param {{alg: string, m: number, t: number, p: number}} params Argon2id parameters (m in KiB).
 * @returns {Promise<{authKey: Uint8Array, kek: Uint8Array}>}
 */
export async function deriveVaultKeys(secret, saltBytes, params) {
  const normalized = normalizeParams(params);
  const master = await computeArgon2Master(secret, saltBytes, normalized);
  const [authKey, kek] = await Promise.all([
    hkdfSha256(master, INFO_AUTH),
    hkdfSha256(master, INFO_KEK),
  ]);
  master.fill(0);
  return { authKey, kek };
}

/** Wraps the DEK: base64(nonce(12) || AES-256-GCM(kek, dek, aad="ww:v2:dek")). */
export async function wrapDek(kek, dekBytes) {
  const nonce = randomBytes(NONCE_BYTES);
  const key = await importAesKey(kek, ['encrypt']);
  const ciphertext = new Uint8Array(
    await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv: nonce, additionalData: encoder.encode(AAD_DEK) },
      key,
      dekBytes
    )
  );
  const blob = new Uint8Array(NONCE_BYTES + ciphertext.length);
  blob.set(nonce, 0);
  blob.set(ciphertext, NONCE_BYTES);
  return bytesToBase64(blob);
}

/**
 * Unwraps the DEK returned by the server.
 *
 * @param {Uint8Array} kek Key-encryption key from deriveVaultKeys.
 * @param {string} encryptedDekB64 base64(nonce || ciphertext+tag).
 * @returns {Promise<Uint8Array>} The 32-byte DEK.
 */
export async function unwrapDek(kek, encryptedDekB64) {
  const blob = base64ToBytes(encryptedDekB64);
  if (blob.length <= NONCE_BYTES) throw new Error('Chave do cofre inválida.');
  const key = await importAesKey(kek, ['decrypt']);
  try {
    const plain = await crypto.subtle.decrypt(
      {
        name: 'AES-GCM',
        iv: blob.slice(0, NONCE_BYTES),
        additionalData: encoder.encode(AAD_DEK),
      },
      key,
      blob.slice(NONCE_BYTES)
    );
    return new Uint8Array(plain);
  } catch {
    throw new Error('Não foi possível abrir o cofre com essa chave.');
  }
}

/** Computes key_check = hex(HKDF(dek, info="ww:v2:check")). */
export async function computeKeyCheck(dekBytes) {
  return bytesToHex(await hkdfSha256(dekBytes, INFO_CHECK));
}

/**
 * Builds the VaultMaterial for a given DEK and secret (fresh salt, default params).
 *
 * @param {string} secret Password or PIN.
 * @param {Uint8Array} dekBytes Existing 32-byte DEK (legacy upgrade) or a fresh one.
 * @returns {Promise<{auth_key: string, kdf_salt: string, kdf_params: object,
 *   encrypted_dek: string, key_check: string}>}
 */
export async function materialForExistingDek(secret, dekBytes) {
  if (!(dekBytes instanceof Uint8Array) || dekBytes.length !== DEK_BYTES) {
    throw new Error('Chave do cofre inválida.');
  }
  const salt = randomBytes(SALT_BYTES);
  const kdfParams = { ...DEFAULT_KDF_PARAMS };
  const { authKey, kek } = await deriveVaultKeys(secret, salt, kdfParams);
  const [encryptedDek, keyCheck] = await Promise.all([
    wrapDek(kek, dekBytes),
    computeKeyCheck(dekBytes),
  ]);
  return {
    auth_key: bytesToBase64(authKey),
    kdf_salt: bytesToBase64(salt),
    kdf_params: kdfParams,
    encrypted_dek: encryptedDek,
    key_check: keyCheck,
  };
}

/**
 * Creates a brand-new vault (random DEK) protected by `secret`.
 *
 * @param {string} secret Password or PIN.
 * @returns {Promise<{material: object, dekB64: string}>}
 */
export async function createVaultMaterial(secret) {
  const dek = randomBytes(DEK_BYTES);
  const material = await materialForExistingDek(secret, dek);
  return { material, dekB64: bytesToBase64(dek) };
}

/**
 * Validates a new password / PIN (client-only policy).
 *
 * @param {string} secret Candidate secret.
 * @returns {string} pt-BR error message, or '' when valid.
 */
export function validateNewSecret(secret) {
  const value = String(secret || '');
  if (value.length < 8) return 'A senha/PIN deve ter pelo menos 8 caracteres.';
  if (/^\d+$/.test(value) && value.length < 10) {
    return 'PINs só com números devem ter pelo menos 10 dígitos.';
  }
  return '';
}

// ---------------------------------------------------------------------------
// Session storage of the unlocked DEK
// ---------------------------------------------------------------------------

/** Returns the stored base64 DEK, or '' when the vault is locked. */
export function getVaultKey() {
  try {
    return sessionStorage.getItem(VAULT_KEY_STORAGE) || '';
  } catch {
    return '';
  }
}

/** Stores the base64 DEK for this tab and notifies any sibling tabs waiting to unlock. */
export function setVaultKey(dekB64, { broadcast = true } = {}) {
  try {
    sessionStorage.setItem(VAULT_KEY_STORAGE, dekB64);
  } catch {
    // storage unavailable (private mode quota): requests will report vault_locked
  }
  if (broadcast && dekB64) {
    postVaultSyncMessage({ type: 'key-response', key: dekB64 });
  }
}

/** Removes the stored DEK. */
export function clearVaultKey() {
  try {
    sessionStorage.removeItem(VAULT_KEY_STORAGE);
  } catch {
    // ignore
  }
}

function postVaultSyncMessage(message) {
  if (typeof BroadcastChannel === 'undefined') return;
  try {
    const channel = new BroadcastChannel(VAULT_SYNC_CHANNEL);
    channel.postMessage(message);
    channel.close();
  } catch {
    // ignore if BroadcastChannel is blocked
  }
}

/** Notifies sibling tabs to clear their in-memory/sessionStorage DEK on logout. */
export function broadcastVaultLogout() {
  postVaultSyncMessage({ type: 'vault-logout' });
}

/**
 * Requests the unlocked DEK from any already-open sibling tab in the same browser session.
 * Never persists the DEK to disk; if all tabs were closed, returns ''.
 */
export function requestVaultKeyFromTabs(timeoutMs = 150) {
  const existing = getVaultKey();
  if (existing) return Promise.resolve(existing);
  if (typeof BroadcastChannel === 'undefined') return Promise.resolve('');

  return new Promise((resolve) => {
    let settled = false;
    let channel;
    let timer;
    const finish = (key) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      try {
        channel?.close();
      } catch {
        // ignore
      }
      resolve(key);
    };
    try {
      channel = new BroadcastChannel(VAULT_SYNC_CHANNEL);
      channel.addEventListener('message', (event) => {
        if (event.data?.type === 'key-response' && typeof event.data.key === 'string') {
          setVaultKey(event.data.key, { broadcast: false });
          finish(event.data.key);
        }
      });
      timer = setTimeout(() => finish(''), timeoutMs);
      channel.postMessage({ type: 'key-request' });
    } catch {
      finish('');
    }
  });
}

/**
 * Keeps the unlocked DEK synchronized across open same-origin tabs via BroadcastChannel.
 *
 * @param {{onRemoteUnlock?: () => void, onRemoteLogout?: () => void}} handlers
 * @returns {() => void} Cleanup callback to close the channel.
 */
export function startVaultTabSync({ onRemoteUnlock, onRemoteLogout } = {}) {
  if (typeof BroadcastChannel === 'undefined') return () => {};
  let channel;
  try {
    channel = new BroadcastChannel(VAULT_SYNC_CHANNEL);
  } catch {
    return () => {};
  }
  channel.addEventListener('message', (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'key-request') {
      const currentKey = getVaultKey();
      if (currentKey) {
        channel.postMessage({ type: 'key-response', key: currentKey });
      }
    } else if (msg.type === 'key-response' && typeof msg.key === 'string' && msg.key) {
      if (!getVaultKey()) {
        setVaultKey(msg.key, { broadcast: false });
        onRemoteUnlock?.();
      }
    } else if (msg.type === 'vault-logout') {
      clearVaultKey();
      onRemoteLogout?.();
    }
  });
  return () => {
    try {
      channel.close();
    } catch {
      // ignore
    }
  };
}
