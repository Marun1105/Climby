// check-release.js — does latest.yml describe exactly the installer beside it?
//
// Installed apps read latest.yml, download the file it names and compare the
// size and checksum. If latest.yml is left over from another build, the update
// downloads and is then rejected, silently, for everyone. It has happened.
//
//   node check-release.js            checks dist/
//   node check-release.js some/dir   checks another folder
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const dir = process.argv[2] || path.join(__dirname, 'dist');
const { version } = require('./package.json');
const problems = [];
const check = (ok, text) => { console.log(`${ok ? 'ok   ' : 'WRONG'} ${text}`); if (!ok) problems.push(text); };

try {
  const yml = fs.readFileSync(path.join(dir, 'latest.yml'), 'utf8');
  const field = (name) => (yml.match(new RegExp(`^${name}: *(\\S+)`, 'm')) || [])[1];
  const size = Number((yml.match(/^ +size: *(\d+)/m) || [])[1]);
  const wanted = `Climby-Setup-${version}.exe`;

  check(field('version') === version, `latest.yml is for ${version} (says ${field('version')})`);
  check(field('path') === wanted, `it names ${wanted} (says ${field('path')})`);
  const exe = fs.readFileSync(path.join(dir, wanted));
  check(exe.length === size, `size: ${exe.length} (latest.yml says ${size})`);
  check(crypto.createHash('sha512').update(exe).digest('base64') === field('sha512'), 'sha512');
  const map = JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(dir, `${wanted}.blockmap`))));
  const mapped = map.files.reduce((sum, f) => sum + f.sizes.reduce((a, b) => a + b, 0), 0);
  check(mapped === exe.length, `the blockmap covers the whole installer (${mapped})`);
} catch (e) {
  check(false, e.message);
}
if (problems.length) process.exit(1);
