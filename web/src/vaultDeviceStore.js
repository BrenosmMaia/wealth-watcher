/**
 * Split-Key persistent browser vault unlock using IndexedDB + non-extractable WebCrypto.
 *
 * The DEK is double-wrapped before being written to IndexedDB:
 *   1. Inner layer: AES-256-GCM with the per-session random `wrap_secret` held only in the
 *      server's `user_sessions` table (destroyed immediately on logout or session expiry).
 *   2. Outer layer: AES-256-GCM with a browser-generated `CryptoKey` marked `extractable: false`
 *      and stored in IndexedDB.
 *
 * Neither the server database nor the local browser profile alone can recover the DEK.
 */
import { base64ToBytes, bytesToBase64, randomBytes } from './vaultCrypto';

const DB_NAME = 'ww_vault_device_v1';
const DB_VERSION = 1;
const STORE_NAME = 'device_vault';
const DEVICE_KEY_ID = 'device_key';
const WRAPPED_DEK_ID = 'wrapped_dek';

const NONCE_BYTES = 12;
const DEK_BYTES = 32;
const encoder = new TextEncoder();

function isDeviceStoreSupported() {
  return (
    typeof indexedDB !== 'undefined' &&
    typeof crypto !== 'undefined' &&
    typeof crypto.subtle !== 'undefined'
  );
}

function openDeviceDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('IndexedDB unavailable'));
  });
}

async function withStore(mode, fn) {
  if (!isDeviceStoreSupported()) return undefined;
  const db = await openDeviceDb();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, mode);
      const store = tx.objectStore(STORE_NAME);
      let result;
      try {
        result = fn(store);
      } catch (err) {
        reject(err);
        return;
      }
      if (result && typeof result.then === 'function') {
        result.then(resolve, reject);
        return;
      }
      tx.oncomplete = () => resolve(result?.result);
      tx.onerror = () => reject(tx.error || new Error('IndexedDB transaction failed'));
      tx.onabort = () => reject(tx.error || new Error('IndexedDB transaction aborted'));
    });
  } finally {
    db.close();
  }
}

function idbGet(store, key) {
  return new Promise((resolve, reject) => {
    const req = store.get(key);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function idbPut(store, key, value) {
  return new Promise((resolve, reject) => {
    const req = store.put(value, key);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

async function getOrCreateDeviceKey() {
  const existing = await withStore('readonly', (store) => idbGet(store, DEVICE_KEY_ID));
  if (existing instanceof CryptoKey) {
    return existing;
  }
  const fresh = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, [
    'encrypt',
    'decrypt',
  ]);
  await withStore('readwrite', (store) => idbPut(store, DEVICE_KEY_ID, fresh));
  return fresh;
}

async function aesGcmWrap(key, plainBytes, aadLabel) {
  const nonce = randomBytes(NONCE_BYTES);
  const ct = new Uint8Array(
    await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv: nonce, additionalData: encoder.encode(aadLabel) },
      key,
      plainBytes
    )
  );
  const out = new Uint8Array(NONCE_BYTES + ct.length);
  out.set(nonce, 0);
  out.set(ct, NONCE_BYTES);
  return out;
}

async function aesGcmUnwrap(key, blob, aadLabel) {
  if (!(blob instanceof Uint8Array) || blob.length <= NONCE_BYTES) {
    throw new Error('Invalid wrapped blob');
  }
  const plain = await crypto.subtle.decrypt(
    {
      name: 'AES-GCM',
      iv: blob.slice(0, NONCE_BYTES),
      additionalData: encoder.encode(aadLabel),
    },
    key,
    blob.slice(NONCE_BYTES)
  );
  return new Uint8Array(plain);
}

async function importServerWrapKey(wrapSecretB64, usages) {
  const raw = base64ToBytes(wrapSecretB64);
  if (raw.length !== DEK_BYTES) {
    throw new Error('Invalid wrap secret length');
  }
  return crypto.subtle.importKey('raw', raw, { name: 'AES-GCM' }, false, usages);
}

/**
 * Persists a Split-Key double-wrapped copy of the DEK in IndexedDB for `userId`.
 * Never throws: degrades silently if IndexedDB or WebCrypto is blocked.
 */
export async function persistVaultKey(userId, dekB64, wrapSecretB64) {
  if (!isDeviceStoreSupported() || !userId || !dekB64 || !wrapSecretB64) return false;
  try {
    const uid = Number(userId);
    const dekBytes = base64ToBytes(dekB64);
    if (dekBytes.length !== DEK_BYTES) return false;
    const [deviceKey, serverKey] = await Promise.all([
      getOrCreateDeviceKey(),
      importServerWrapKey(wrapSecretB64, ['encrypt']),
    ]);
    const inner = await aesGcmWrap(serverKey, dekBytes, `ww:v2:device:inner:${uid}`);
    const outer = await aesGcmWrap(deviceKey, inner, `ww:v2:device:outer:${uid}`);
    await withStore('readwrite', (store) =>
      idbPut(store, WRAPPED_DEK_ID, { userId: uid, blob: outer, updatedAt: Date.now() })
    );
    return true;
  } catch {
    return false;
  }
}

/** Returns true when IndexedDB holds a wrapped DEK matching `userId`. */
export async function hasPersistedVaultKey(userId) {
  if (!isDeviceStoreSupported() || !userId) return false;
  try {
    const rec = await withStore('readonly', (store) => idbGet(store, WRAPPED_DEK_ID));
    return Boolean(rec && rec.userId === Number(userId) && rec.blob instanceof Uint8Array);
  } catch {
    return false;
  }
}

/**
 * Unwraps the Split-Key DEK from IndexedDB using the active session's `wrapSecretB64`.
 * Clears any stale/corrupted record on failure and returns '' instead of throwing.
 */
export async function restorePersistedVaultKey(userId, wrapSecretB64) {
  if (!isDeviceStoreSupported() || !userId || !wrapSecretB64) return '';
  try {
    const uid = Number(userId);
    const [deviceKey, rec] = await withStore('readonly', (store) =>
      Promise.all([idbGet(store, DEVICE_KEY_ID), idbGet(store, WRAPPED_DEK_ID)])
    );
    if (!(deviceKey instanceof CryptoKey) || !rec || rec.userId !== uid) {
      return '';
    }
    const serverKey = await importServerWrapKey(wrapSecretB64, ['decrypt']);
    const inner = await aesGcmUnwrap(deviceKey, rec.blob, `ww:v2:device:outer:${uid}`);
    const dekBytes = await aesGcmUnwrap(serverKey, inner, `ww:v2:device:inner:${uid}`);
    if (dekBytes.length !== DEK_BYTES) {
      await clearPersistedVaultKey();
      return '';
    }
    return bytesToBase64(dekBytes);
  } catch {
    await clearPersistedVaultKey();
    return '';
  }
}

/** Clears both the wrapped DEK and the non-extractable device key from IndexedDB. */
export async function clearPersistedVaultKey() {
  if (!isDeviceStoreSupported()) return;
  try {
    await withStore('readwrite', (store) => {
      store.clear();
    });
  } catch {
    // ignore storage errors on cleanup
  }
}
