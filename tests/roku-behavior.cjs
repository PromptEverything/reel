const path = require('node:path');
const brs = require('../roku/tools/node_modules/@rokucommunity/brs');
const root = path.resolve(__dirname, '../roku');
const files = ['source/util.brs', 'source/captions.brs', 'components/ReelScene.brs', 'components/Playback.brs', 'components/Captions.brs', 'components/Cast.brs', 'components/Screen.brs', 'components/Pairing.brs', 'components/Sections.brs'].map(f => path.join(root, f));
let output = '';
let errors = '';
brs.execute([...files, path.join(__dirname, 'roku-behavior.brs')], {
  root,
  stdout: {write(value) { output += value; process.stdout.write(value); }},
  stderr: {write(value) { errors += value; process.stderr.write(value); }},
}).then(async () => {
  if (errors || output.includes('FAIL:') || !output.includes('Roku behavior checks')) process.exitCode = 1;
  await brs.execute([path.join(root, 'components/ReelCard.brs'), path.join(__dirname, 'roku-card-behavior.brs')], {
    root,
    stdout: {write(value) { output += value; process.stdout.write(value); }},
    stderr: {write(value) { errors += value; process.stderr.write(value); }},
  });
  if (errors || output.includes('FAIL:') || !output.includes('Roku card checks')) process.exitCode = 1;
}).catch(error => { console.error(error); process.exitCode = 1; });
