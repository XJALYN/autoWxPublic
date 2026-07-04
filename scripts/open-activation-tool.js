#!/usr/bin/env node
/**
 * Open the activation code generator in the default browser.
 */
const { execFile } = require('child_process');
const path = require('path');

const htmlPath = path.join(__dirname, '..', 'tools', 'activation-generator.html');

function openFile(file) {
  if (process.platform === 'darwin') {
    execFile('open', [file], (err) => {
      if (err) console.error(err.message);
    });
    return;
  }
  if (process.platform === 'win32') {
    execFile('cmd', ['/c', 'start', '', file], (err) => {
      if (err) console.error(err.message);
    });
    return;
  }
  execFile('xdg-open', [file], (err) => {
    if (err) console.error(err.message);
  });
}

openFile(htmlPath);
console.log('Opening activation generator:', htmlPath);
