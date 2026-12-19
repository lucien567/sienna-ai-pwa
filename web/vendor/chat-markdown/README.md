# Chat Markdown vendor bundle

`engine.mjs` bundles Markdown-it 15.1.0 (MIT), Highlight.js 11.13.0
(BSD-3-Clause), and markdown-it-task-lists 2.1.1 (ISC). Highlight.js includes
only JavaScript, TypeScript, Python, and JSON. The bundle is served locally
and needs no package installation on the phone. See [LICENSES.txt](LICENSES.txt).

To regenerate it in a temporary npm project, copy `entry.mjs` there and run:

```sh
npm install --save-exact markdown-it@15.1.0 highlight.js@11.13.0 markdown-it-task-lists@2.1.1 esbuild@0.28.1 argparse@3.0.4 entities@8.1.0 linkify-it@6.1.2 mdurl@2.1.0 punycode.js@2.3.1 uc.micro@3.0.0
npx esbuild entry.mjs --bundle --minify --format=esm --outfile=engine.mjs
```

Copy the resulting `engine.mjs` here and regenerate the PWA shell.
