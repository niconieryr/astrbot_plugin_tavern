import { build } from 'esbuild'
import { compileScript, parse } from '@vue/compiler-sfc'
import { readFile, writeFile, readdir } from 'node:fs/promises'
import path from 'node:path'

const result = await build({
  entryPoints: ['src/main.js'],
  bundle: true,
  format: 'iife',
  target: 'es2022',
  minify: true,
  metafile: true,
  outfile: '../views/panel/console.js',
  define: {
    'process.env.NODE_ENV': '"production"',
    __VUE_OPTIONS_API__: 'false',
    __VUE_PROD_DEVTOOLS__: 'false',
    __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: 'false',
  },
  plugins: [
    {
      name: 'vue',
      setup(ctx) {
        ctx.onLoad({ filter: /\.vue$/ }, async ({ path: filename }) => {
          const { descriptor, errors } = parse(await readFile(filename, 'utf8'), { filename })
          if (errors.length) throw errors[0]
          const id = path.basename(filename, '.vue')
          return {
            contents: compileScript(descriptor, { id, inlineTemplate: true }).content,
            loader: 'js',
          }
        })
      },
    },
  ],
})
const packages = new Set()
for (const file of Object.values(result.metafile.outputs))
  for (const [entry, meta] of Object.entries(file.inputs)) {
    const pkg = entry.match(/^node_modules\/((?:@[^/]+\/)?[^/]+)/)
    if (pkg && meta.bytesInOutput) packages.add(pkg[1])
  }
const notices = []
for (const pkg of [...packages].sort()) {
  const dir = 'node_modules/' + pkg
  const license = (await readdir(dir)).find((x) => /^license(?:\.md|\.txt)?$/i.test(x))
  if (!license) throw Error('Missing license for ' + pkg)
  notices.push(pkg + '\n' + (await readFile(dir + '/' + license, 'utf8')).trim())
}
await writeFile('../views/panel/NOTICE.txt', notices.join('\n\n') + '\n')
console.log(Object.keys(result.metafile.outputs), [...packages].sort())
