let csrf = ''

export function setCsrf(value) {
  csrf = value || ''
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const fallbackMessages = {
  400: 'Запрос не удалось обработать. Проверьте данные и повторите попытку.',
  401: 'Сеанс истёк. Войдите в систему снова.',
  403: 'У вас нет прав для этого действия.',
  404: 'Запись не найдена. Обновите страницу.',
  409: 'Действие сейчас недоступно. Обновите страницу и попробуйте снова.',
  422: 'Проверьте введённые данные.',
}
const fieldNames = {
  username: 'логин', full_name: 'имя', password: 'пароль',
  title: 'название', type: 'тип', executor_id: 'исполнитель', reviewer_id: 'проверяющий',
  due_at: 'плановая дата', proposed_due_at: 'новая дата', body: 'текст',
}

function errorMessage(payload, status) {
  if (status === 503 && typeof payload?.detail === 'string' && payload.detail.trim()) return payload.detail
  if (status >= 500) return 'Ошибка сервера. Попробуйте ещё раз позже.'
  const detail = payload?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length) {
    const fields = [...new Set(detail.flatMap(item => item.loc?.slice(1).map(part => fieldNames[part]).filter(Boolean) || []))]
    return fields.length ? `Проверьте поля: ${fields.join(', ')}.` : 'Проверьте введённые данные.'
  }
  return fallbackMessages[status] || (status >= 500
    ? 'Ошибка сервера. Попробуйте ещё раз позже.'
    : 'Не удалось выполнить действие. Попробуйте ещё раз.')
}

export async function api(path, options = {}) {
  const headers = {...(options.headers || {})}
  let body = options.body
  if (body && !(body instanceof FormData) && typeof body !== 'string') {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(body)
  }
  if (options.method && options.method !== 'GET') headers['X-CSRF-Token'] = csrf

  let response
  try {
    response = await fetch('/api' + path, {...options, body, headers, credentials: 'include'})
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError('Не удалось связаться с сервером. Проверьте подключение и попробуйте снова.', 0)
  }

  if (!response.ok) {
    let payload = null
    try { payload = await response.json() } catch {}
    throw new ApiError(errorMessage(payload, response.status), response.status)
  }

  if (response.status === 204 || response.status === 205) return null
  if (response.headers.get('content-type')?.includes('application/json')) {
    const text = await response.text()
    if (!text) return null
    try { return JSON.parse(text) }
    catch { throw new ApiError('Сервер вернул некорректный ответ. Обновите страницу и попробуйте снова.', response.status) }
  }
  return response
}
