// The client must never surface a raw SyntaxError for a non-JSON response.
const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path'), Module = require('node:module')

function load(entry) {
  const root = path.resolve(__dirname, '..')
  const result = require('esbuild').buildSync({
    entryPoints: [path.join(root, entry)], write: false, bundle: true, format: 'cjs',
    platform: 'node', jsx: 'automatic', alias: { '@': path.join(root, 'src') },
    external: ['react', 'react-dom']
  })
  const m = new Module(path.join(root, 'api-client-test.cjs'), module)
  m.filename = path.join(root, 'api-client-test.cjs'); m.paths = module.paths
  m._compile(result.outputFiles[0].text, m.filename)
  return m.exports
}

const { createApiClient } = load('src/lib/apiClient.ts')

const respond = (body, init = {}) => async () => new Response(body, init)

test('json error payloads keep the server message', async () => {
  global.fetch = respond(JSON.stringify({ error: '计划不存在或已过期' }), { status: 404 })
  const api = createApiClient(() => 'token')
  await assert.rejects(api('/api/tasks/save-draft', {}), /计划不存在或已过期/)
})

test('an html error page becomes a readable status message', async () => {
  global.fetch = respond('<html><body>Bad Gateway</body></html>', { status: 502 })
  const api = createApiClient(() => 'token')
  await assert.rejects(api('/api/state'), /服务返回 502/)
})

test('an empty success body is reported instead of crashing the render', async () => {
  global.fetch = respond('', { status: 200 })
  const api = createApiClient(() => 'token')
  await assert.rejects(api('/api/state'), /空响应或非 JSON/)
})

test('a json success body is returned as-is', async () => {
  global.fetch = respond(JSON.stringify({ ok: true }), { status: 200 })
  const api = createApiClient(() => 'token')
  assert.deepEqual(await api('/api/state'), { ok: true })
})
