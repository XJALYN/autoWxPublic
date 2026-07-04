#!/usr/bin/env node
/**
 * One-time setup: generate Ed25519 key pair for license activation.
 *
 * Usage: node scripts/generate-activation-keys.js [--force]
 *
 * Private key -> keys/activation-private.pem (gitignored, admin only)
 * Public key  -> keys/activation-public.pem + app/js/activation-public-key.js
 */
const fs = require('fs');
const path = require('path');
const {
  generateKeyPair,
  getDefaultKeyPaths,
  exportBrowserPublicKey,
} = require('./activation-crypto');

const ROOT = path.join(__dirname, '..');
const force = process.argv.includes('--force');
const paths = getDefaultKeyPaths(ROOT);

if (!fs.existsSync(paths.keysDir)) {
  fs.mkdirSync(paths.keysDir, { recursive: true });
}

if (fs.existsSync(paths.privateKey) && !force) {
  console.error('Keys already exist. Use --force to regenerate (invalidates all existing codes).');
  console.error(`  Private: ${paths.privateKey}`);
  console.error(`  Public:  ${paths.publicKey}`);
  process.exit(1);
}

const { publicKey, privateKey } = generateKeyPair();

fs.writeFileSync(paths.privateKey, privateKey, { mode: 0o600 });
fs.writeFileSync(paths.publicKey, publicKey, 'utf8');
exportBrowserPublicKey(publicKey, paths.browserKey);

console.log('Activation key pair generated.');
console.log(`  Private key (KEEP SECRET): ${paths.privateKey}`);
console.log(`  Public key:                ${paths.publicKey}`);
console.log(`  Browser embed:             ${paths.browserKey}`);
console.log('');
console.log('Next steps:');
console.log('  1. Never commit the private key.');
console.log('  2. Generate codes: node scripts/generate-activation-code.js <deviceId>');
console.log('  3. Or open tools/activation-generator.html and load the private key file.');
