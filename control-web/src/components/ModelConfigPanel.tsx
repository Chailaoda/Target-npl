import { useCallback, useEffect, useState } from 'react'
import { Check, Cpu, Pencil, Plus, Trash2 } from 'lucide-react'
import type { Api } from '../lib/apiClient'
import type { Notices } from '../hooks/useConfigDraft'

export interface ModelPresetView {
  id: string
  name: string
  provider: string
  base_url: string
  model: string
  proxy_mode: 'direct' | 'system'
  has_api_key: boolean
  api_key_masked: string
  is_local: boolean
}

export interface ModelConfigState {
  active_id: string
  active: ModelPresetView
  presets: ModelPresetView[]
  supported_proxy_modes?: { local: string[]; https: string[] }
}

type Props = {
  api: Api
  notices: Notices
}

const EMPTY_FORM = {
  id: '',
  name: '',
  base_url: 'http://127.0.0.1:18080/v1',
  model: '',
  api_key: '',
  proxy_mode: 'direct' as 'direct' | 'system',
}

export default function ModelConfigPanel({ api, notices }: Props) {
  const [state, setState] = useState<ModelConfigState | null>(null)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState(false)
  const [originalBaseUrl, setOriginalBaseUrl] = useState('')
  const [form, setForm] = useState(EMPTY_FORM)

  const load = useCallback(async () => {
    try {
      const data = await api<ModelConfigState>('/api/model-config')
      if (data && Array.isArray(data.presets)) {
        setState(data)
        setLoadError('')
      }
    } catch (err: any) {
      const msg = err?.message || '读取模型 API 配置失败'
      setLoadError(msg)
      notices.fail(msg)
    }
  }, [api, notices])

  useEffect(() => {
    void load()
  }, [load])

  const normalizedBaseUrl = form.base_url.trim().replace(/\/+$/, '')
  const isLocalUrl = normalizedBaseUrl.startsWith('http://')
  const endpointChanged = Boolean(form.id && originalBaseUrl && normalizedBaseUrl !== originalBaseUrl)
  const needsApiKey = !isLocalUrl && (!form.id || endpointChanged)

  const startCreate = () => {
    setForm(EMPTY_FORM)
    setOriginalBaseUrl('')
    setEditing(true)
  }

  const startEdit = (preset: ModelPresetView) => {
    setForm({
      id: preset.id,
      name: preset.name,
      base_url: preset.base_url,
      model: preset.model,
      api_key: '',
      proxy_mode: preset.is_local ? 'direct' : preset.proxy_mode,
    })
    setOriginalBaseUrl(preset.base_url.trim().replace(/\/+$/, ''))
    setEditing(true)
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const preset: Record<string, string> = {
        name: form.name.trim() || form.model.trim(),
        base_url: form.base_url.trim(),
        model: form.model.trim(),
        proxy_mode: isLocalUrl ? 'direct' : form.proxy_mode,
      }
      if (form.id) preset.id = form.id
      if (form.api_key.trim()) preset.api_key = form.api_key.trim()
      const next = await api<ModelConfigState>('/api/model-config', {
        action: 'upsert',
        preset,
        activate: true,
      })
      setState(next)
      setEditing(false)
      setForm(EMPTY_FORM)
      notices.notify(`已保存并切换模型：${next.active.name}`)
    } catch (err: any) {
      notices.fail(err?.message || '保存模型配置失败')
    } finally {
      setSaving(false)
    }
  }

  const handleActivate = async (presetId: string) => {
    setSaving(true)
    try {
      const next = await api<ModelConfigState>('/api/model-config', {
        action: 'activate',
        preset_id: presetId,
      })
      setState(next)
      notices.notify(`已切换模型：${next.active.name}`)
    } catch (err: any) {
      notices.fail(err?.message || '切换模型失败')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (presetId: string) => {
    setSaving(true)
    try {
      const next = await api<ModelConfigState>('/api/model-config', {
        action: 'delete',
        preset_id: presetId,
      })
      setState(next)
      notices.notify('已删除模型预设')
    } catch (err: any) {
      notices.fail(err?.message || '删除模型预设失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="model-config">
      <div className="model-config-head">
        <span className="field-label" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <Cpu size={13} />模型 API 配置
          {state && <small>当前：{state.active.name}（{state.active.model}）</small>}
        </span>
        <button type="button" className="btn btn-sm btn-ghost" onClick={startCreate} disabled={saving}>
          <Plus size={13} />添加模型 API
        </button>
      </div>

      {loadError && !state && (
        <div className="model-preset-item">
          <span className="model-preset-meta">模型配置加载失败：{loadError}</span>
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => void load()}>重试</button>
        </div>
      )}

      {state && (
        <div className="model-preset-list">
          {state.presets.map(preset => {
            const active = preset.id === state.active_id
            return (
              <div key={preset.id} className={`model-preset-item ${active ? 'active' : ''}`}>
                <div className="model-preset-info">
                  <div className="model-preset-title">
                    <b>{preset.name}</b>
                    {active && <span className="tag"><Check size={11} />生效中</span>}
                    <span className="tag">{preset.is_local ? '本机回环' : 'HTTPS'}</span>
                  </div>
                  <div className="model-preset-meta mono">
                    {preset.model} · {preset.base_url} · Key: {preset.has_api_key ? preset.api_key_masked : '未填'}
                  </div>
                </div>
                <div className="model-preset-actions">
                  {!active && (
                    <button type="button" className="btn btn-sm btn-ghost" onClick={() => handleActivate(preset.id)} disabled={saving}>
                      启用
                    </button>
                  )}
                  <button type="button" className="btn btn-sm btn-ghost" onClick={() => startEdit(preset)} disabled={saving} aria-label={`编辑 ${preset.name}`}>
                    <Pencil size={12} />
                  </button>
                  {!active && (
                    <button type="button" className="btn btn-sm btn-ghost" onClick={() => handleDelete(preset.id)} disabled={saving} aria-label={`删除 ${preset.name}`}>
                      <Trash2 size={12} />
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {editing && (
        <div className="model-form">
          <div className="adv-grid">
            <label className="field">
              <span className="field-label">名称</span>
              <input className="input" value={form.name} onChange={e => setForm(f => ({ ...f, name: e.target.value }))} placeholder="如：MagPie 本机 / DeepSeek 线上" />
            </label>
            <label className="field">
              <span className="field-label">模型 ID</span>
              <input className="input mono" value={form.model} onChange={e => setForm(f => ({ ...f, model: e.target.value }))} placeholder="如：our-free-model/stepfun-ai/step-5-preview" />
            </label>
            <label className="field span-2">
              <span className="field-label">Base URL（本机 http://127.0.0.1:端口/v1 或公网 https://.../v1）</span>
              <input className="input mono" value={form.base_url} onChange={e => setForm(f => ({ ...f, base_url: e.target.value }))} placeholder="http://127.0.0.1:18080/v1" />
            </label>
            <label className="field">
              <span className="field-label">
                API Key
                <small>{endpointChanged && !isLocalUrl ? '已更换地址，需重新填写' : form.id ? '留空保留原密钥' : isLocalUrl ? '本机可留空默认 magpie' : '必填'}</small>
              </span>
              <input className="input mono" type="password" value={form.api_key} onChange={e => setForm(f => ({ ...f, api_key: e.target.value }))} placeholder={endpointChanged && !isLocalUrl ? '请重新输入新地址 API Key' : form.id ? '留空不修改' : isLocalUrl ? 'magpie' : 'sk-...'} />
            </label>
            <label className="field">
              <span className="field-label">网络模式</span>
              <select className="select" value={isLocalUrl ? 'direct' : form.proxy_mode} disabled={isLocalUrl} onChange={e => setForm(f => ({ ...f, proxy_mode: e.target.value as 'direct' | 'system' }))}>
                <option value="direct">直连（direct）</option>
                {!isLocalUrl && <option value="system">跟随系统代理（system）</option>}
              </select>
            </label>
          </div>
          <div className="model-form-actions">
            <button type="button" className="btn btn-sm btn-primary" onClick={handleSave} disabled={saving || !form.base_url.trim() || !form.model.trim() || (needsApiKey && !form.api_key.trim())}>
              保存并启用
            </button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => { setEditing(false); setForm(EMPTY_FORM) }} disabled={saving}>
              取消
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
