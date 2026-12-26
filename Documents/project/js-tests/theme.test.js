// theme.test.js — which theme somebody starts on.
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { load } = require('./load');

function start(saved, systemDark) {
  const media = () => ({ matches: systemDark, addEventListener() {} });
  const win = load([], { matchMedia: media });
  if (saved) win.localStorage.setItem('climby-theme', saved);
  const fs = require('node:fs'), path = require('node:path');
  const { FRONTEND } = require('./load');
  win.eval(fs.readFileSync(path.join(FRONTEND, 'theme.js'), 'utf8'));
  return win.document.documentElement.getAttribute('data-palette');
}

test('nobody has chosen: dark, also on a device set to light', () => {
  assert.equal(start(null, false), 'midnight');
  assert.equal(start(null, true), 'midnight');
});

test('a chosen theme stays, and Auto still follows the device', () => {
  assert.equal(start('daylight', true), 'daylight');
  assert.equal(start('light', true), 'daylight');
  assert.equal(start('auto', false), 'daylight');
  assert.equal(start('auto', true), 'midnight');
});
