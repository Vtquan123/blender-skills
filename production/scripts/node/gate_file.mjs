// Shared by the Node gates (G6, G7).
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';

export const fileSha256 = (path) => createHash('sha256').update(readFileSync(path)).digest('hex');

// An earlier result is kept as gate-<id>.<n>.json, so a rerun never hides a failure.
export function writeGate(path, gate) {
  const target = resolve(path);
  mkdirSync(dirname(target), { recursive: true });
  if (existsSync(target)) {
    const stem = target.replace(/\.json$/, '');
    let n = 1;
    while (existsSync(`${stem}.${n}.json`)) n += 1;
    renameSync(target, `${stem}.${n}.json`);
  }
  writeFileSync(target, JSON.stringify(gate, null, 2));
}
