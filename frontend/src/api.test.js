import assert from 'node:assert/strict'
import test from 'node:test'

import { api, ApiError, setCsrf } from './api.js'

test('DELETE accepts an empty 204 response and sends CSRF', async () => {
  const originalFetch = globalThis.fetch
  let request
  setCsrf('test-csrf')
  globalThis.fetch = async (url, options) => {
    request = {url, options}
    return new Response(null, {status: 204, headers: {'content-type': 'application/json'}})
  }
  try {
    assert.equal(await api('/users/2', {method: 'DELETE'}), null)
    assert.equal(request.url, '/api/users/2')
    assert.equal(request.options.headers['X-CSRF-Token'], 'test-csrf')
  } finally {
    setCsrf('')
    globalThis.fetch = originalFetch
  }
})

test('API shows the Russian explanation of a deletion conflict', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => new Response(JSON.stringify({detail: 'Сначала завершите поручение №12.'}), {
    status: 409, headers: {'content-type': 'application/json'},
  })
  try {
    await assert.rejects(api('/users/2', {method: 'DELETE'}), error =>
      error instanceof ApiError && error.status === 409 && error.message === 'Сначала завершите поручение №12.')
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('empty server errors and network failures have Russian messages', async () => {
  const originalFetch = globalThis.fetch
  try {
    globalThis.fetch = async () => new Response(null, {status: 500})
    await assert.rejects(api('/users/2', {method: 'DELETE'}), error =>
      error instanceof ApiError && error.status === 500 && error.message.includes('Ошибка сервера'))
    globalThis.fetch = async () => { throw new TypeError('Failed to fetch') }
    await assert.rejects(api('/users/2', {method: 'DELETE'}), error =>
      error instanceof ApiError && error.status === 0 && error.message.includes('Не удалось связаться с сервером'))
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('validation errors use Russian field names', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => new Response(JSON.stringify({detail: [
    {loc: ['body', 'username'], msg: 'String should match pattern'},
  ]}), {status: 422, headers: {'content-type': 'application/json'}})
  try {
    await assert.rejects(api('/users', {method: 'POST'}), error =>
      error instanceof ApiError && error.status === 422 && error.message === 'Проверьте поля: логин.')
  } finally {
    globalThis.fetch = originalFetch
  }
})
