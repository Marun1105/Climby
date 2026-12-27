// desktop/check-release.js: the last look before installed apps are offered an
// update. A latest.yml that belongs to another build fails for everyone.
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
const { spawnSync } = require('node:child_process');

const DESKTOP = path.join(__dirname, '..', 'desktop');
const { version } = require(path.join(DESKTOP, 'package.json'));

function release({ of = version, described = 'the installer', mapped } = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'climby-release-'));
  const exe = Buffer.from('the installer');
  const name = `Climby-Setup-${version}.exe`;
  const sha = crypto.createHash('sha512').update(described).digest('base64');
  fs.writeFileSync(path.join(dir, name), exe);
  fs.writeFileSync(path.join(dir, `${name}.blockmap`),
    zlib.gzipSync(JSON.stringify({ files: [{ sizes: [mapped ?? exe.length] }] })));
  const named = `Climby-Setup-${of}.exe`;
  fs.writeFileSync(path.join(dir, 'latest.yml'),
    `version: ${of}\nfiles:\n  - url: ${named}\n    sha512: ${sha}\n    size: ${described.length}\npath: ${named}\nsha512: ${sha}\n`);
  const run = spawnSync(process.execPath, [path.join(DESKTOP, 'check-release.js'), dir], { encoding: 'utf8' });
  fs.rmSync(dir, { recursive: true });
  return run;
}

test('files that belong together pass', () => {
  const run = release();
  assert.equal(run.status, 0, run.stdout);
});

test('a latest.yml, a version or a blockmap from another build is caught', () => {
  assert.equal(release({ described: 'an older one!' }).status, 1);   // same size, other checksum
  assert.equal(release({ described: 'a longer, older one' }).status, 1);
  assert.equal(release({ of: '0.0.1' }).status, 1);
  assert.equal(release({ mapped: 5 }).status, 1);
});

test('a missing file is said, not thrown', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'climby-release-'));
  const run = spawnSync(process.execPath, [path.join(DESKTOP, 'check-release.js'), dir], { encoding: 'utf8' });
  fs.rmSync(dir, { recursive: true });
  assert.equal(run.status, 1);
  assert.match(run.stdout, /WRONG .*latest\.yml/);
});
