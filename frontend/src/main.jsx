import React, { useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

const STATUS = {new:'Новая', read:'Прочитана', in_progress:'В работе', review:'На проверке', done:'Выполнена', cancelled:'Отменена'}
const TYPE = {urgent:'Срочный', recurring:'Повторяющийся', optional:'Опциональный', important:'Важный'}
const fmt = value => value ? new Intl.DateTimeFormat('ru-RU', {dateStyle:'short', timeStyle:'short'}).format(new Date(value)) : '—'
const localInput = value => { if (!value) return ''; const d = new Date(value); return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16) }
const dueIso = (date, time='') => date ? new Date(`${date}T${time || '23:59'}`).toISOString() : null
const emptyFilters = () => ({q:'', status:'', type:'', executor_id:'', author_id:'', overdue:false, assigned_to_me:false})
const humanSize = n => n < 1024 ? `${n} Б` : n < 1048576 ? `${(n/1024).toFixed(1)} КБ` : `${(n/1048576).toFixed(1)} МБ`

let csrf = ''
async function api(path, options={}) {
  const headers = {...(options.headers || {})}
  if (options.body && !(options.body instanceof FormData) && typeof options.body !== 'string') { headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(options.body) }
  if (options.method && options.method !== 'GET') headers['X-CSRF-Token'] = csrf
  const response = await fetch('/api'+path, {...options, headers, credentials:'include'})
  if (!response.ok) {
    let detail = `Ошибка ${response.status}`
    try { const data = await response.json(); detail = typeof data.detail === 'string' ? data.detail : Array.isArray(data.detail) ? data.detail.map(item=>item.msg).join('; ') : JSON.stringify(data.detail) } catch {}
    throw new Error(detail)
  }
  if (response.headers.get('content-type')?.includes('application/json')) return response.json()
  return response
}

function App() {
  const [me, setMe] = useState(null)
  const [loading, setLoading] = useState(true)
  const [users, setUsers] = useState([])
  const [tasks, setTasks] = useState([])
  const [selected, setSelected] = useState(null)
  const [page, setPage] = useState('list')
  const [filters, setFilters] = useState(emptyFilters)
  const [error, setError] = useState('')
  const [toast, setToast] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  const showToast = value => { setToast(value); setTimeout(()=>setToast(''), 4000) }
  const navigate = (next, id=null) => {
    setError(''); setPage(next); setSelected(id)
    const path = next === 'detail' ? `/tasks/${id}` : next === 'list' ? '/' : `/${next}`
    history.pushState({}, '', path)
  }
  const refresh = () => setRefreshKey(v=>v+1)
  useEffect(() => {
    const route = () => { const match = location.pathname.match(/^\/tasks\/(\d+)/); if (match) {setPage('detail');setSelected(Number(match[1]))} else if (['/new','/users','/profile'].includes(location.pathname)) setPage(location.pathname.slice(1)); else setPage('list') }
    route(); addEventListener('popstate', route)
    api('/auth/me').then(data=>{csrf=data.csrf;setMe(data.user)}).catch(()=>{}).finally(()=>setLoading(false))
    return ()=>removeEventListener('popstate', route)
  }, [])
  useEffect(() => { if (!me) return; Promise.all([api('/users'), api('/tasks')]).then(([u,t])=>{setUsers(u);setTasks(t)}).catch(e=>setError(e.message)) }, [me,refreshKey])

  const unreadCount = tasks.filter(t=>t.unread && (t.executor?.id===me?.id || t.reviewer?.id===me?.id)).length
  const activeCount = tasks.filter(t=>!['done','cancelled'].includes(t.status)).length
  const overdueCount = tasks.filter(t=>t.overdue).length
  const filtered = useMemo(()=>tasks.filter(t=>{
    if(filters.q && !(`${t.title} ${t.id}`.toLowerCase().includes(filters.q.toLowerCase()))) return false
    if(filters.status && t.status!==filters.status) return false
    if(filters.type && t.type!==filters.type) return false
    if(filters.executor_id && t.executor?.id!==Number(filters.executor_id)) return false
    if(filters.author_id && t.author?.id!==Number(filters.author_id)) return false
    if(filters.overdue && !t.overdue) return false
    if(filters.assigned_to_me && t.executor?.id!==me?.id && t.reviewer?.id!==me?.id) return false
    return true
  }),[tasks,filters,me])
  const query = new URLSearchParams(Object.entries(filters).filter(([k,v])=>v!=='' && v!==false)).toString()
  async function exportExcel() {
    try { const response=await api('/tasks/export?'+query); const blob=await response.blob(); const url=URL.createObjectURL(blob); const a=document.createElement('a'); a.href=url;a.download='porucheniya.xlsx';a.click();URL.revokeObjectURL(url) } catch(e){setError(e.message)}
  }
  async function logout() { try {await api('/auth/logout',{method:'POST'})} catch{} csrf=''; setMe(null);navigate('list') }
  if (loading) return <div className="splash">Загрузка поручений…</div>
  if (!me) return <Login onLogin={data=>{csrf=data.csrf;setMe(data.user)}} />
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">↗</span><div><strong>Поручения</strong></div></div>
      <nav className="nav">
        <button className={page==='list'&&!filters.assigned_to_me&&!filters.author_id&&!filters.overdue?'active':''} onClick={()=>{setFilters(emptyFilters());navigate('list')}}><span>▦</span> Все поручения <b>{tasks.length}</b></button>
        <button className={page==='list'&&filters.assigned_to_me?'active':''} onClick={()=>{setFilters({...emptyFilters(),assigned_to_me:true});navigate('list')}}><span>◉</span> Мне назначено <b>{tasks.filter(t=>t.executor?.id===me.id||t.reviewer?.id===me.id).length}</b></button>
        <button className={page==='list'&&filters.author_id===String(me.id)?'active':''} onClick={()=>{setFilters({...emptyFilters(),author_id:String(me.id)});navigate('list')}}><span>✎</span> Мои поручения</button>
        <button className={page==='list'&&filters.overdue?'active':''} onClick={()=>{setFilters({...emptyFilters(),overdue:true});navigate('list')}}><span>◷</span> Просрочено <b>{overdueCount}</b></button>
        {me.is_admin && <button className={page==='users'?'active':''} onClick={()=>navigate('users')}><span>♙</span> Пользователи</button>}
      </nav>
      <div className="sidebar-foot"><div className="avatar">{me.full_name?.slice(0,1).toUpperCase()}</div><div><strong>{me.full_name}</strong><small>{me.is_admin?'Администратор':'Пользователь'}</small></div><button className="dots" onClick={()=>navigate('profile')} title="Профиль">⋯</button></div>
    </aside>
    <div className="main-area">
      <header className="topbar"><div className="breadcrumb">Поручения <span>/</span> {page==='detail' ? `Поручение №${selected}` : page==='new'?'Новое поручение':page==='users'?'Пользователи':page==='profile'?'Профиль':'Поручения'}</div><div className="topbar-right">{unreadCount>0 && <span className="new-indicator">● {unreadCount} новых</span>}<span className="top-avatar">{me.full_name?.slice(0,1).toUpperCase()}</span></div></header>
      <main className="content">
        {error && <div className="alert">{error}<button onClick={()=>setError('')}>×</button></div>}
        {page==='list' && <>
          <div className="heading-row"><div><h1>{filters.assigned_to_me?'Мне назначено':filters.author_id===String(me.id)?'Мои поручения':filters.overdue?'Просрочено':'Поручения'}</h1></div><button className="primary" onClick={()=>navigate('new')}>＋ Новое поручение</button></div>
          {!filters.assigned_to_me && !filters.author_id && !filters.overdue && <div className="stats"><div className="stat"><span>Всего поручений</span><strong>{tasks.length}</strong><small>В общей базе</small></div><div className="stat"><span>В работе</span><strong>{activeCount}</strong><small>Требуют внимания</small></div><div className="stat"><span>Новые для вас</span><strong>{unreadCount}</strong><small>Ещё не открыты</small></div><div className="stat"><span>Просрочено</span><strong>{overdueCount}</strong><small>Срок уже прошёл</small></div></div>}
          <section className="panel task-panel"><div className="panel-top"><div><h2>Список поручений</h2><p>{filtered.length} из {tasks.length}</p></div><button className="secondary" onClick={exportExcel}>↧ Выгрузить в Excel</button></div>
            <div className="filters"><input placeholder="Поиск по названию или номеру" value={filters.q} onChange={e=>setFilters({...filters,q:e.target.value})}/><select value={filters.status} onChange={e=>setFilters({...filters,status:e.target.value})}><option value="">Все статусы</option>{Object.entries(STATUS).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><select value={filters.type} onChange={e=>setFilters({...filters,type:e.target.value})}><option value="">Все типы</option>{Object.entries(TYPE).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><select value={filters.author_id} onChange={e=>setFilters({...filters,author_id:e.target.value})}><option value="">Все авторы</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select><select value={filters.executor_id} onChange={e=>setFilters({...filters,executor_id:e.target.value})}><option value="">Все исполнители</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select><label className="check"><input type="checkbox" checked={filters.overdue} onChange={e=>setFilters({...filters,overdue:e.target.checked})}/> Просроченные</label></div>
            <div className="table-wrap"><table><thead><tr><th>ПОРУЧЕНИЕ</th><th>ТИП</th><th>СТАТУС</th><th>ИСПОЛНИТЕЛЬ</th><th>СРОК</th><th></th></tr></thead><tbody>{filtered.map(t=><tr key={t.id} onClick={()=>navigate('detail',t.id)} className={t.unread?'unread-row':''}><td><div className="task-name">{t.unread && <i className="unread-dot"/>}{t.title}</div><div className="task-sub">№{String(t.id).padStart(4,'0')} · {t.author?.full_name}</div></td><td><span className={'type type-'+t.type}>{TYPE[t.type]}</span></td><td><span className={'status status-'+t.status}>{STATUS[t.status]}</span></td><td>{t.executor?.full_name}</td><td className={t.overdue?'overdue-text':''}>{fmt(t.due_at)}</td><td className="chevron">›</td></tr>)}</tbody></table>{filtered.length===0 && <div className="empty">Поручений по выбранным условиям нет.</div>}</div>
          </section>
        </>}
        {page==='new' && <TaskForm users={users} onDone={task=>{refresh();navigate('detail',task.id)}} onCancel={()=>navigate('list')} />}
        {page==='detail' && <Detail key={selected} id={selected} me={me} users={users} onBack={()=>{refresh();navigate('list')}} onChanged={refresh} onError={e=>setError(e.message)} showToast={showToast}/>}
        {page==='users' && me.is_admin && <Users users={users} onChanged={refresh} onError={e=>setError(e.message)}/>}
        {page==='profile' && <Profile me={me} logout={logout} showToast={showToast} onUserChange={setMe}/>}
      </main>
    </div>
    {toast && <div className="toast">{toast}</div>}
  </div>
}

function Login({onLogin}) {
  const [username,setUsername]=useState(''), [password,setPassword]=useState(''), [error,setError]=useState(''), [busy,setBusy]=useState(false)
  async function submit(e){e.preventDefault();setBusy(true);setError('');try{onLogin(await api('/auth/login',{method:'POST',body:{username,password}}))}catch(err){setError(err.message)}finally{setBusy(false)}}
  return <div className="login-screen"><div className="login-side"><form className="login-card" onSubmit={submit}><div className="login-logo">↗ Поручения</div><h2>Вход в систему</h2>{error && <div className="alert">{error}</div>}<label>Логин<input autoComplete="username" value={username} onChange={e=>setUsername(e.target.value)} required/></label><label>Пароль<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} required/></label><button className="primary wide" disabled={busy}>{busy?'Вход…':'Войти'}</button></form></div></div>
}

function TaskForm({users,onDone,onCancel,initial=null,onSave=null}) {
  const [form,setForm]=useState(initial ? {title:initial.title,description:initial.description,type:initial.type,executor_id:String(initial.executor?.id),reviewer_id:String(initial.reviewer?.id||''),due_date:localInput(initial.due_at).slice(0,10),due_time:localInput(initial.due_at).slice(11,16),visibility:initial.visibility} : {title:'',description:'',type:'important',executor_id:'',reviewer_id:'',due_date:'',due_time:'',visibility:'public'})
  const [busy,setBusy]=useState(false), [error,setError]=useState('')
  const set=(key,value)=>setForm({...form,[key]:value})
  async function submit(e){e.preventDefault();setBusy(true);setError('');try{const {due_date,due_time,...fields}=form;const payload={...fields,executor_id:Number(form.executor_id),reviewer_id:form.reviewer_id?Number(form.reviewer_id):null,due_at:dueIso(due_date,due_time)};const task=await api(initial?`/tasks/${initial.id}`:'/tasks',{method:initial?'PATCH':'POST',body:payload});(onSave||onDone)(task)}catch(err){setError(err.message)}finally{setBusy(false)}}
  return <><div className="heading-row"><div><div className="eyebrow">{initial?'РЕДАКТИРОВАНИЕ':'НОВОЕ ПОРУЧЕНИЕ'}</div><h1>{initial?'Изменить поручение':'Создать поручение'}</h1><p>Укажите исполнителя, срок и необходимые детали.</p></div></div><form className="panel form-panel" onSubmit={submit}>{error&&<div className="alert">{error}</div>}<div className="form-grid"><label className="full">Название поручения <span>*</span><input value={form.title} onChange={e=>set('title',e.target.value)} placeholder="Например, подготовить отчёт за декабрь" required maxLength={250}/></label><label>Исполнитель <span>*</span><select value={form.executor_id} onChange={e=>set('executor_id',e.target.value)} required><option value="">Выберите исполнителя</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select></label><label>Проверяющий <small>необязательно</small><select value={form.reviewer_id} onChange={e=>set('reviewer_id',e.target.value)}><option value="">Без проверки</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select></label><label>Тип поручения <span>*</span><select value={form.type} onChange={e=>set('type',e.target.value)}>{Object.entries(TYPE).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label><div className="due-fields"><label>Плановая дата выполнения <span>*</span><input type="date" value={form.due_date} onInput={e=>set('due_date',e.target.value)} required/></label><label>Время <small>необязательно</small><input type="time" value={form.due_time} onInput={e=>set('due_time',e.target.value)} step="60"/></label><small className="due-hint">Если время не указано, срок — 23:59 выбранного дня.</small></div><label className="full">Описание<textarea rows="6" value={form.description} onChange={e=>set('description',e.target.value)} placeholder="Что требуется сделать, ожидаемый результат, важные детали…"/></label><label className="full">Доступ<select value={form.visibility} onChange={e=>set('visibility',e.target.value)}><option value="public">Видно всем пользователям</option><option value="private">Только участникам и администратору</option></select></label></div><div className="form-actions"><button type="button" className="secondary" onClick={onCancel}>Отмена</button><button className="primary" disabled={busy}>{busy?'Сохранение…':initial?'Сохранить изменения':'Создать поручение'}</button></div></form></>
}

function Detail({id,me,users,onBack,onChanged,onError,showToast}) {
  const [task,setTask]=useState(null), [tab,setTab]=useState('comments'), [comment,setComment]=useState(''), [edit,setEdit]=useState(false), [busy,setBusy]=useState(false), [reason,setReason]=useState(''), [requestDate,setRequestDate]=useState(''), [requestTime,setRequestTime]=useState(''), [requestReason,setRequestReason]=useState(''), [newExecutor,setNewExecutor]=useState('')
  async function load(mark=false){try{const data=await api(`/tasks/${id}`);setTask(data);if(mark && data.unread){await api(`/tasks/${id}/seen`,{method:'POST'});const fresh=await api(`/tasks/${id}`);setTask(fresh);onChanged()}}catch(e){onError(e)}}
  useEffect(()=>{load(true)},[id])
  async function action(path,body){setBusy(true);try{await api(`/tasks/${id}/${path}`,{method:'POST',body});await load();onChanged();showToast('Изменения сохранены')}catch(e){onError(e)}finally{setBusy(false)}}
  async function addComment(e){e.preventDefault();if(!comment.trim())return;await action('comments',{body:comment});setComment('')}
  async function upload(e){const file=e.target.files?.[0];if(!file)return;const body=new FormData();body.append('upload',file);await action('files',body);e.target.value=''}
  if(!task)return <div className="loading-panel">Загрузка поручения…</div>
  const isAuthor=task.author?.id===me.id, isExec=task.executor?.id===me.id, isReviewer=task.reviewer?.id===me.id, canEdit=isAuthor||me.is_admin
  const active=!['done','cancelled'].includes(task.status)
  if(edit)return <TaskForm users={users} initial={task} onSave={()=>{setEdit(false);load();onChanged()}} onCancel={()=>setEdit(false)}/>
  return <><button className="back" onClick={onBack}>← Все поручения</button><div className="detail-head"><div><div className="eyebrow">ПОРУЧЕНИЕ №{String(task.id).padStart(4,'0')}</div><h1>{task.title}</h1><div className="head-badges"><span className={'status status-'+task.status}>{STATUS[task.status]}</span><span className={'type type-'+task.type}>{TYPE[task.type]}</span>{task.overdue&&<span className="overdue-pill">Просрочено</span>}{task.visibility==='private'&&<span className="private-pill">Закрытый доступ</span>}</div></div><div className="detail-actions">{canEdit&&active&&<button className="secondary" onClick={()=>setEdit(true)}>✎ Изменить</button>}{active&&isExec&&['new','read'].includes(task.status)&&<button className="primary" disabled={busy} onClick={()=>action('start')}>Принять в работу</button>}{active&&isExec&&task.status==='in_progress'&&task.reviewer&&<button className="primary" disabled={busy} onClick={()=>action('submit-review')}>Отправить на проверку</button>}{active&&isExec&&task.status==='in_progress'&&!task.reviewer&&<button className="primary" disabled={busy} onClick={()=>action('complete')}>Завершить</button>}{task.status==='review'&&isReviewer&&<><button className="secondary" disabled={busy} onClick={()=>action('return')}>Вернуть на доработку</button><button className="primary" disabled={busy} onClick={()=>action('complete')}>Подтвердить выполнение</button></>}{['done','cancelled'].includes(task.status)&&isAuthor&&<button className="primary" onClick={()=>action('reopen')}>Возобновить</button>}</div></div>
    <div className="detail-grid"><div className="detail-main"><section className="panel description-panel"><h2>Описание</h2><p className="description-text">{task.description||'Описание не добавлено.'}</p></section><section className="panel files-panel"><div className="section-title"><h2>Файлы <span>{task.files.length}</span></h2><label className="upload-button">＋ Прикрепить файл<input type="file" onChange={upload} hidden/></label></div>{task.files.length?task.files.map(f=><a className="file-row" key={f.id} href={`/api/tasks/${id}/files/${f.id}`}><span className="file-icon">▤</span><span><strong>{f.filename}</strong><small>{humanSize(f.size)} · {f.uploaded_by?.full_name} · {fmt(f.created_at)}</small></span><span>↧</span></a>):<div className="muted">Файлов пока нет. Максимальный размер — 25 МБ.</div>}</section><section className="panel activity-panel"><div className="tabs"><button className={tab==='comments'?'selected':''} onClick={()=>setTab('comments')}>Комментарии <span>{task.comments.length}</span></button><button className={tab==='history'?'selected':''} onClick={()=>setTab('history')}>История <span>{task.history.length}</span></button></div>{tab==='comments'?<><div className="feed">{task.comments.length?task.comments.map(c=><div className="feed-item" key={c.id}><div className="avatar small">{c.author?.full_name.slice(0,1)}</div><div><div className="feed-meta"><strong>{c.author?.full_name}</strong><span>{fmt(c.created_at)}</span></div><p>{c.body}</p></div></div>):<div className="muted">Комментариев пока нет.</div>}</div><form className="comment-form" onSubmit={addComment}><textarea value={comment} onChange={e=>setComment(e.target.value)} placeholder="Напишите комментарий…" rows="3"/><button className="primary" disabled={busy||!comment.trim()}>Отправить комментарий</button></form></>:<div className="feed">{task.history.map(h=><div className="history-item" key={h.id}><span className="history-dot"/><div><strong>{h.actor?.full_name||'Система'}</strong> · {eventLabel(h)}<small>{fmt(h.created_at)}</small></div></div>)}</div>}</section></div>
    <aside className="detail-side"><section className="panel info-panel"><h2>Информация</h2><Info label="Автор" value={task.author?.full_name}/><Info label="Исполнитель" value={task.executor?.full_name}/><Info label="Проверяющий" value={task.reviewer?.full_name||'Не назначен'}/><div className="separator"/><Info label="Создано" value={fmt(task.created_at)}/><Info label="Плановый срок" value={fmt(task.due_at)} danger={task.overdue}/><Info label="Фактически выполнено" value={fmt(task.completed_at)}/></section>
      {active&&(canEdit)&&<section className="panel side-panel"><h2>Управление</h2><label className="field-label">Причина отмены <small>необязательно</small><textarea rows="2" value={reason} onChange={e=>setReason(e.target.value)} placeholder="Укажите причину…"/></label><button className="danger-button" onClick={()=>action('cancel',{reason})}>Отменить поручение</button></section>}
      {active&&isExec&&task.status!=='review'&&<section className="panel side-panel"><h2>Передать исполнителю</h2><p className="muted">Статус сохранится, новый исполнитель получит уведомление в Telegram.</p><label className="field-label">Новый исполнитель<select value={newExecutor} onChange={e=>setNewExecutor(e.target.value)}><option value="">Выберите сотрудника</option>{users.filter(u=>u.is_active&&u.id!==me.id).map(u=><option value={u.id} key={u.id}>{u.full_name}</option>)}</select></label><button className="secondary wide" disabled={!newExecutor||busy} onClick={async()=>{setBusy(true);try{await api(`/tasks/${id}`,{method:'PATCH',body:{executor_id:Number(newExecutor)}});setNewExecutor('');await load();onChanged();showToast('Исполнитель изменён')}catch(e){onError(e)}finally{setBusy(false)}}}>Передать поручение</button></section>}
      {active&&isExec&&task.status!=='review'&&<section className="panel side-panel"><h2>Перенос срока</h2><p className="muted">Отправьте автору новый срок и причину.</p><div className="request-date-fields"><label className="field-label">Новая дата<input type="date" value={requestDate} onInput={e=>setRequestDate(e.target.value)}/></label><label className="field-label">Время <small>необязательно</small><input type="time" value={requestTime} onInput={e=>setRequestTime(e.target.value)} step="60"/></label><small className="due-hint">Без времени — 23:59 выбранного дня.</small></div><label className="field-label">Причина<textarea rows="2" value={requestReason} onChange={e=>setRequestReason(e.target.value)}/></label><button className="secondary wide" disabled={!requestDate||!requestReason.trim()} onClick={()=>{action('deadline-requests',{proposed_due_at:dueIso(requestDate,requestTime),reason:requestReason});setRequestDate('');setRequestTime('');setRequestReason('')}}>Запросить перенос</button></section>}
      {task.deadline_requests?.length>0&&<section className="panel side-panel"><h2>Запросы переноса</h2>{task.deadline_requests.map(r=><div className="request" key={r.id}><strong>{fmt(r.proposed_due_at)}</strong><small>{r.requester?.full_name} · {r.status==='pending'?'Ожидает решения':r.status==='approved'?'Одобрен':'Отклонён'}</small><p>{r.reason}</p>{r.status==='pending'&&isAuthor&&<div className="request-actions"><button className="secondary" onClick={()=>action(`deadline-requests/${r.id}/decision`,{approve:false})}>Отклонить</button><button className="primary" onClick={()=>action(`deadline-requests/${r.id}/decision`,{approve:true})}>Одобрить</button></div>}</div>)}</section>}
    </aside></div></>
}

function Info({label,value,danger}){return <div className="info-row"><span>{label}</span><strong className={danger?'overdue-text':''}>{value}</strong></div>}
function eventLabel(h){const d=h.details||{};if(h.kind==='status')return `статус: ${STATUS[d.from]||d.from} → ${STATUS[d.to]||d.to}`;if(h.kind==='edited')return 'изменил поля: '+Object.keys(d).join(', ');if(h.kind==='created')return 'создал поручение';if(h.kind==='comment')return 'добавил комментарий';if(h.kind==='file_added')return `прикрепил файл ${d.filename}`;if(h.kind==='deadline_requested')return 'запросил перенос срока';if(h.kind==='deadline_decided')return d.decision==='approved'?'одобрил перенос срока':'отклонил перенос срока';if(h.kind==='deadline_changed')return 'изменил плановый срок';if(h.kind==='cancel_reason')return d.reason?`причина отмены: ${d.reason}`:'отменил без причины';return h.kind}

function Users({users,onChanged,onError}){
  const [form,setForm]=useState({username:'',full_name:'',password:'',is_admin:false}),[busy,setBusy]=useState(false)
  async function submit(e){e.preventDefault();setBusy(true);try{await api('/users',{method:'POST',body:form});setForm({username:'',full_name:'',password:'',is_admin:false});onChanged()}catch(err){onError(err)}finally{setBusy(false)}}
  async function toggle(u){try{await api(`/users/${u.id}`,{method:'PATCH',body:{is_active:!u.is_active}});onChanged()}catch(err){onError(err)}}
  return <><div className="heading-row"><div><div className="eyebrow">АДМИНИСТРИРОВАНИЕ</div><h1>Пользователи</h1><p>Управляйте доступом сотрудников к системе.</p></div></div><div className="users-grid"><section className="panel"><div className="panel-top"><h2>Сотрудники</h2><span className="muted">{users.length} всего</span></div>{users.map(u=><div className="user-row" key={u.id}><div className="avatar">{u.full_name.slice(0,1)}</div><div><strong>{u.full_name}</strong><small>@{u.username} · {u.is_admin?'администратор':'пользователь'} · Telegram {u.telegram_connected?'подключён':'не подключён'}</small></div><button className="secondary" onClick={()=>toggle(u)}>{u.is_active?'Отключить':'Включить'}</button></div>)}</section><form className="panel create-user" onSubmit={submit}><h2>Новый пользователь</h2><label>Имя<input required value={form.full_name} onChange={e=>setForm({...form,full_name:e.target.value})}/></label><label>Логин<input required minLength={3} maxLength={80} value={form.username} onChange={e=>setForm({...form,username:e.target.value})}/></label><label>Пароль<input required minLength={10} type="password" value={form.password} onChange={e=>setForm({...form,password:e.target.value})}/></label><label className="check"><input type="checkbox" checked={form.is_admin} onChange={e=>setForm({...form,is_admin:e.target.checked})}/> Администратор</label><button className="primary wide" disabled={busy}>Создать пользователя</button></form></div></>
}

function Profile({me,logout,showToast,onUserChange}){
  const [link,setLink]=useState(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [copied,setCopied]=useState(false)

  useEffect(()=>{
    let active=true
    api('/auth/me').then(data=>{if(active)onUserChange(data.user)}).catch(()=>{})
    return ()=>{active=false}
  },[])

  useEffect(()=>{
    if(!link)return
    let active=true
    const timer=setInterval(async()=>{
      try{
        const result=await api(`/telegram/link/${link.id}`)
        if(!active)return
        if(result.status==='connected'){
          const data=await api('/auth/me')
          if(!active)return
          onUserChange(data.user)
          setLink(null)
          setError('')
          showToast('Telegram подключён')
        }else if(result.status==='expired'||result.status==='replaced'){
          setLink(null)
          setError(result.status==='expired'?'Срок действия кода истёк. Получите новый.':'Выдан новый код. Используйте последний код.')
        }
      }catch(err){if(active)setError(err.message)}
    },2500)
    return ()=>{active=false;clearInterval(timer)}
  },[link?.id])

  async function connect(){
    setBusy(true);setError('');setCopied(false)
    try{setLink(await api('/telegram/link',{method:'POST'}))}
    catch(err){setError(err.message)}
    finally{setBusy(false)}
  }

  async function copyCommand(){
    try{await navigator.clipboard.writeText(`/connect ${link.code}`);setCopied(true)}
    catch{setError('Не удалось скопировать команду. Введите её в чате вручную.')}
  }

  return <><div className="heading-row"><div><div className="eyebrow">НАСТРОЙКИ</div><h1>Профиль</h1><p>Личная учётная запись и связь с мессенджером.</p></div></div><div className="profile-grid"><section className="panel profile-card"><div className="avatar large">{me.full_name.slice(0,1)}</div><h2>{me.full_name}</h2><p>@{me.username}</p><span className="status status-read">{me.is_admin?'Администратор':'Пользователь'}</span><button className="secondary wide" onClick={logout}>Выйти</button></section><section className="panel telegram-card"><div className="telegram-icon">✈</div><h2>Telegram</h2><p>Подключите бота для получения поручений и подтверждения прочтения.</p><div className="connection-state">● {me.telegram_connected?'Подключён':'Не подключён'}</div>{error&&<div className="alert">{error}</div>}<button className="primary" disabled={busy} onClick={connect}>{busy?'Получение кода…':me.telegram_connected?'Подключить другой чат':'Получить код подключения'}</button>{link&&<div className="link-box"><strong>Одноразовый код</strong><code className="telegram-code">{link.code}</code><p>Откройте бота и отправьте ему команду:</p><code className="telegram-command">/connect {link.code}</code><div className="telegram-link-actions"><a href={link.bot_url} target="_blank" rel="noreferrer">Открыть бота ↗</a><button className="secondary" onClick={copyCommand}>{copied?'Скопировано':'Скопировать команду'}</button></div><small>Код действует 10 минут и может быть использован один раз. Статус обновится автоматически.</small></div>}</section></div></>
}

createRoot(document.getElementById('root')).render(<App />)
