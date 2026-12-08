const { test, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path'), Module = require('node:module')
const { JSDOM } = require('jsdom')

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://model-config.invalid' })
Object.assign(global, {
  window: dom.window, document: dom.window.document,
  HTMLElement: dom.window.HTMLElement, localStorage: dom.window.localStorage,
  IS_REACT_ACT_ENVIRONMENT: true,
})
Object.defineProperty(global, 'navigator', { value: dom.window.navigator, configurable: true })
const React = require('react')
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react')

function load(entry) {
  const root = path.resolve(__dirname, '..')
  const result = require('esbuild').buildSync({
    entryPoints: [path.join(root, entry)], write: false, bundle: true, format: 'cjs',
    platform: 'node', jsx: 'automatic', alias: { '@': path.join(root, 'src') },
    external: ['react', 'react-dom'],
  })
  const m = new Module(path.join(root, 'model-config-test.cjs'), module)
  m.filename = path.join(root, 'model-config-test.cjs'); m.paths = module.paths
  m._compile(result.outputFiles[0].text, m.filename)
  return m.exports
}

const { default: ModelConfigPanel } = load('src/components/ModelConfigPanel.tsx')
afterEach(() => cleanup())

test('ModelConfigPanel loads masked presets and lets user add and switch models', async () => {
  const calls = []
  let state = {
    active_id: 'magpie-default',
    active: {
      id: 'magpie-default', name: 'MagPie 本机默认', provider: 'magpie',
      base_url: 'http://127.0.0.1:18080/v1', model: 'our-free-model/demo',
      proxy_mode: 'direct', has_api_key: true, api_key_masked: '****', is_local: true,
    },
    presets: [
      {
        id: 'magpie-default', name: 'MagPie 本机默认', provider: 'magpie',
        base_url: 'http://127.0.0.1:18080/v1', model: 'our-free-model/demo',
        proxy_mode: 'direct', has_api_key: true, api_key_masked: '****', is_local: true,
      },
    ],
  }
  const api = async (url, body) => {
    calls.push({ url, body })
    if (!body) return state
    if (body.action === 'upsert') {
      const added = {
        id: 'remote-1', name: body.preset.name, provider: 'openai_compatible',
        base_url: body.preset.base_url, model: body.preset.model,
        proxy_mode: body.preset.proxy_mode, has_api_key: true, api_key_masked: 'sk-****9999', is_local: false,
      }
      state = { active_id: added.id, active: added, presets: [...state.presets, added] }
      return state
    }
    if (body.action === 'activate') {
      const target = state.presets.find(p => p.id === body.preset_id)
      state = { ...state, active_id: target.id, active: target }
      return state
    }
    return state
  }
  const notices = { notify: () => {}, fail: () => {}, clear: () => {} }
  render(React.createElement(ModelConfigPanel, { api, notices }))
  await waitFor(() => assert.ok(screen.getByText('MagPie 本机默认')))

  fireEvent.click(screen.getByRole('button', { name: /添加模型 API/ }))
  fireEvent.change(screen.getByPlaceholderText(/MagPie 本机/), { target: { value: '外部测试' } })
  fireEvent.change(screen.getByPlaceholderText(/our-free-model/), { target: { value: 'demo-chat' } })
  fireEvent.change(screen.getByPlaceholderText('http://127.0.0.1:18080/v1'), { target: { value: 'https://api.example.com/v1' } })
  fireEvent.change(screen.getByPlaceholderText('sk-...'), { target: { value: 'sk-test-12349999' } })
  fireEvent.click(screen.getByRole('button', { name: '保存并启用' }))

  await waitFor(() => assert.ok(screen.getByText('外部测试')))
  const upsertCall = calls.find(c => c.body?.action === 'upsert')
  assert.equal(upsertCall.body.preset.base_url, 'https://api.example.com/v1')
  assert.equal(upsertCall.body.preset.model, 'demo-chat')

  fireEvent.click(screen.getByRole('button', { name: '启用' }))
  await waitFor(() => assert.ok(calls.some(c => c.body?.action === 'activate' && c.body.preset_id === 'magpie-default')))
})

test('ModelConfigPanel surfaces initial load error with retry', async () => {
  const errors = []
  const api = async () => { throw new Error('控制端暂不可达') }
  const notices = { notify: () => {}, fail: msg => errors.push(msg), clear: () => {} }
  render(React.createElement(ModelConfigPanel, { api, notices }))
  await waitFor(() => assert.ok(screen.getByText(/模型配置加载失败：控制端暂不可达/)))
  assert.ok(errors.includes('控制端暂不可达'))
  assert.ok(screen.getByRole('button', { name: '重试' }))
})

test('ModelConfigPanel treats missing presets payload as load error with retry', async () => {
  const errors = []
  const api = async () => ({})
  const notices = { notify: () => {}, fail: msg => errors.push(msg), clear: () => {} }
  render(React.createElement(ModelConfigPanel, { api, notices }))
  await waitFor(() => assert.ok(screen.getByText(/模型配置加载失败：模型 API 配置响应格式无效/)))
  assert.ok(errors.includes('模型 API 配置响应格式无效'))
  assert.ok(screen.getByRole('button', { name: '重试' }))
})
