#!/usr/bin/env node
/**
 * CLI tool to generate activation codes (admin/vendor).
 *
 * Usage:
 *   node scripts/generate-activation-code.js <deviceId>
 *   node scripts/generate-activation-code.js <deviceId> --private-key /path/to/key.pem
 */
const fs = require('fs');
const path = require('path');
const {
  createActivationCode,
  readKeyFile,
  getDefaultKeyPaths,
  ACTIVATION_WINDOW_MS,
} = require('./activation-crypto');

const ROOT = path.join(__dirname, '..');
const paths = getDefaultKeyPaths(ROOT);

const args = process.argv.slice(2).filter((a) => !a.startsWith('--'));
const deviceId = args[0];
const pkFlag = process.argv.indexOf('--private-key');
const privateKeyPath =
  pkFlag >= 0 ? process.argv[pkFlag + 1] : paths.privateKey;

if (!deviceId) {
  console.error('Usage: node scripts/generate-activation-code.js <deviceId> [--private-key path]');
  process.exit(1);
}

if (!fs.existsSync(privateKeyPath)) {
  console.error(`Private key not found: ${privateKeyPath}`);
  console.error('Run: node scripts/generate-activation-keys.js');
  process.exit(1);
}

const privateKeyPem = readKeyFile(privateKeyPath);
const issuedAt = Date.now();
const code = createActivationCode(privateKeyPem, deviceId, issuedAt);
const expiresAt = new Date(issuedAt + ACTIVATION_WINDOW_MS);

console.log('Device ID:     ', deviceId);
console.log('Issued at:     ', new Date(issuedAt).toISOString());
console.log('Activate before:', expiresAt.toISOString(), '(7 days)');
console.log('');
console.log('Activation code:');
console.log(code);
