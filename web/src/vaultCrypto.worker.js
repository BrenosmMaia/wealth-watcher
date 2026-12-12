/**
 * Dedicated Web Worker for Argon2id key derivation.
 *
 * Running Argon2id off the main thread keeps the UI responsive and ensures the
 * 64 MiB WebAssembly memory buffer is reclaimed immediately when terminated.
 */
import { argon2id } from 'hash-wasm';

globalThis.addEventListener('message', async (event) => {
  const { passwordBytes, saltBytes, m, t, p } = event.data;
  try {
    const master = await argon2id({
      password: new Uint8Array(passwordBytes),
      salt: new Uint8Array(saltBytes),
      parallelism: p,
      iterations: t,
      memorySize: m,
      hashLength: 32,
      outputType: 'binary',
    });
    globalThis.postMessage({ ok: true, master: master.buffer }, [master.buffer]);
  } catch (err) {
    globalThis.postMessage({
      ok: false,
      error: err?.message || 'Falha na derivação de chave.',
    });
  }
});
