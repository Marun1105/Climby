// load.js — runs one of the frontend's plain <script> files in a sandbox.
//
// The frontend has no build step and no modules: each file is a script that
// puts one object on window (window.Mirror, window.Md, window.Net). So a test
// gives it a window of its own, a jsdom one when the script touches the DOM,
// runs the file in it with vm, and reads what it left there. Nothing is
// bundled or rewritten; the bytes tested are the bytes the browser gets.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { JSDOM } = require('jsdom');

const FRONTEND = path.join(__dirname, '..', 'frontend');

// files: paths under frontend/, run in order. globals: extra names on window.
// url: the page's address, for a script that reads location.
// Returns the window; window.get('Net') reads a top-level name a script
// declared with const (those live in the script scope, not on window).
function load(files, globals = {}, url = 'http://localhost/') {
  const dom = new JSDOM('<!DOCTYPE html><html><body></body></html>', { runScripts: 'outside-only', url });
  const win = dom.window;
  Object.assign(win, globals);
  const ctx = dom.getInternalVMContext();
  for (const file of [].concat(files)) {
    const src = fs.readFileSync(path.join(FRONTEND, file), 'utf8');
    vm.runInContext(src, ctx, { filename: file });
  }
  win.get = name => vm.runInContext(name, ctx);
  return win;
}

module.exports = { load, FRONTEND };
