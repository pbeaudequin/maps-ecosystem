import {defineConfig} from 'vite';
import {cpSync} from 'node:fs';
import {resolve} from 'node:path';
export default defineConfig({
  base: './',
  define: {'process.env.NODE_ENV': JSON.stringify('production')},
  plugins: [{name: 'local-fonts', closeBundle() {cpSync('node_modules/@excalidraw/excalidraw/dist/prod/fonts', '../static/annotations/fonts', {recursive: true}); cpSync('EXCALIDRAW-LICENSE.txt', '../static/annotations/EXCALIDRAW-LICENSE.txt'); cpSync('FONT-NOTICES.md', '../static/annotations/FONT-NOTICES.md');}}],
  build: {
    outDir: '../static/annotations', emptyOutDir: true,
    lib: {entry: resolve(import.meta.dirname, 'editor.jsx'), formats: ['es'], fileName: () => 'editor.js'},
    rollupOptions: {output: {assetFileNames: asset => asset.names?.some(n => n.endsWith('.css')) ? 'editor.css' : '[name][extname]'}},
  },
});
