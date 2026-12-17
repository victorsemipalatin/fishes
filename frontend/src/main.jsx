import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { dueIso, formatDate, maskDate, maskTime, parseDate, parseTime } from './date.js'
import { api, setCsrf } from './api.js'
import './style.css'

const STATUS = {new:'Новая', read:'Прочитана', in_progress:'В работе', review:'На проверке', done:'Выполнена', cancelled:'Отменена'}
const TYPE = {urgent:'Срочный', recurring:'Повторяющийся', optional:'Опциональный', important:'Важный'}
const fmt = value => value ? new Intl.DateTimeFormat('ru-RU', {dateStyle:'short', timeStyle:'short'}).format(new Date(value)) : '—'
const localInput = value => { if (!value) return ''; const d = new Date(value); return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16) }
const LIST_PATHS = {all:'/', assigned:'/assigned', mine:'/mine', overdue:'/overdue'}
const emptyFilters = () => ({q:'', status:'', type:'', executor_id:'', author_id:'', overdue:false})
function routeFromLocation() {
  const match = location.pathname.match(/^\/tasks\/(\d+)$/)
  if (match) return {page:'detail', selected:Number(match[1]), backPath:history.state?.from || null}
  if (['/new','/users','/profile'].includes(location.pathname)) return {page:location.pathname.slice(1)}
  const view = Object.entries(LIST_PATHS).find(([,path])=>path===location.pathname)?.[0] || 'all'
  const params = new URLSearchParams(location.search)
  return {page:'list', view, filters:{
    q:params.get('q')||'', status:params.get('status')||'', type:params.get('type')||'',
    executor_id:params.get('executor_id')||'', author_id:params.get('author_id')||'', overdue:params.get('overdue')==='true'
  }}
}
function taskQuery(view, filters, userId) {
  const params = new URLSearchParams()
  for (const [key,value] of Object.entries(filters)) if (value!=='' && value!==false) params.set(key,String(value))
  if (view==='assigned') params.set('assigned_to_me','true')
  if (view==='mine') params.set('author_id',String(userId))
  if (view==='overdue') params.set('overdue','true')
  return params.toString()
}
const humanSize = n => n < 1024 ? `${n} Б` : n < 1048576 ? `${(n/1024).toFixed(1)} КБ` : `${(n/1048576).toFixed(1)} МБ`
const MAX_FILE_SIZE = 25 * 1024 * 1024

function App() {
  const [me, setMe] = useState(null)
  const [loading, setLoading] = useState(true)
  const [users, setUsers] = useState([])
  const [overview, setOverview] = useState([])
  const [listTasks, setListTasks] = useState([])
  const [listLoading, setListLoading] = useState(false)
  const [route, setRoute] = useState(routeFromLocation)
  const [error, setError] = useState('')
  const [toast, setToast] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [navOpen, setNavOpen] = useState(false)
  const {page, selected, view='all', filters=emptyFilters()} = route
  const currentSection = page==='list' ? {all:'Все поручения',assigned:'Мне назначено',mine:'Созданные мной',overdue:'Просрочено'}[view] : page==='new' ? 'Новое поручение' : page==='detail' ? `Поручение №${selected}` : page==='users' ? 'Пользователи' : 'Профиль'

  const showToast = value => { setToast(value); setTimeout(()=>setToast(''), 4000) }
  const navigateTo = (path, state={}) => {
    setNavOpen(false)
    setError('')
    history.pushState(state, '', path)
    setRoute(routeFromLocation())
  }
  const navigate = (next, id=null) => navigateTo(next==='detail'?`/tasks/${id}`:next==='list'?'/':`/${next}`, next==='detail'&&page==='list'?{from:location.pathname+location.search}:{})
  const setFilter = (key, value) => {
    const params = new URLSearchParams(location.search)
    if (value==='' || value===false) params.delete(key)
    else params.set(key,String(value))
    const query = params.toString()
    history.replaceState(history.state, '', location.pathname+(query?`?${query}`:''))
    setRoute(routeFromLocation())
  }
  const refresh = () => setRefreshKey(v=>v+1)
  useEffect(() => {
    const onPopState = () => { setNavOpen(false); setRoute(routeFromLocation()) }
    addEventListener('popstate', onPopState)
    api('/sessions/current').then(data=>{setCsrf(data.csrf);setMe(data.user)}).catch(()=>{}).finally(()=>setLoading(false))
    return ()=>removeEventListener('popstate', onPopState)
  }, [])
  useEffect(() => {
    if (!me) return
    let active = true
    Promise.all([api('/users'), api('/tasks')]).then(([u,t])=>{if(active){setUsers(u);setOverview(t)}}).catch(e=>{if(active)setError(e.message)})
    return ()=>{active=false}
  }, [me?.id,refreshKey])
  const query = taskQuery(view, filters, me?.id)
  useEffect(() => {
    if (!me || page!=='list') return
    const controller = new AbortController()
    setListLoading(true)
    const timer = setTimeout(()=>{
      api('/tasks'+(query?`?${query}`:''),{signal:controller.signal})
        .then(setListTasks)
        .catch(e=>{if(!controller.signal.aborted){setListTasks([]);setError(e.message)}})
        .finally(()=>{if(!controller.signal.aborted)setListLoading(false)})
    }, filters.q ? 250 : 0)
    return ()=>{clearTimeout(timer);controller.abort()}
  }, [route,me?.id,refreshKey])

  const unreadCount = overview.filter(t=>t.unread && (t.executor?.id===me?.id || t.reviewer?.id===me?.id)).length
  const activeCount = overview.filter(t=>!['done','cancelled'].includes(t.status)).length
  const overdueCount = overview.filter(t=>t.overdue).length
  const assignedCount = overview.filter(t=>t.executor?.id===me?.id||t.reviewer?.id===me?.id).length
  async function exportExcel() {
    try { const response=await api('/tasks.xlsx?'+query); const blob=await response.blob(); const url=URL.createObjectURL(blob); const a=document.createElement('a'); a.href=url;a.download='Поручения.xlsx';a.click();URL.revokeObjectURL(url) } catch(e){setError(e.message)}
  }
  async function logout() { try {await api('/sessions/current',{method:'DELETE'})} catch{} setCsrf(''); setMe(null);navigate('list') }
  if (loading) return <div className="splash">Загрузка поручений…</div>
  if (!me) return <Login onLogin={data=>{setCsrf(data.csrf);setMe(data.user)}} />
  return <div className="app-shell">
    <header className={'sidebar'+(navOpen?' menu-open':'')} onKeyDown={e=>{if(e.key==='Escape'&&navOpen){setNavOpen(false);e.currentTarget.querySelector('.mobile-nav-toggle')?.focus()}}}>
      <div className="brand"><strong>Поручения</strong></div>
      <button type="button" className="mobile-nav-toggle" aria-controls="main-nav" aria-expanded={navOpen} onClick={()=>setNavOpen(open=>!open)}>
        <span><small>Раздел</small><strong>{currentSection}</strong></span><span className="nav-caret" aria-hidden="true"/>
      </button>
      <nav id="main-nav" className="nav" aria-label="Основная навигация">
        <button className={page==='list'&&view==='all'?'active':''} aria-current={page==='list'&&view==='all'?'page':undefined} onClick={()=>navigateTo('/')}>Все поручения <b>{overview.length}</b></button>
        <button className={page==='list'&&view==='assigned'?'active':''} aria-current={page==='list'&&view==='assigned'?'page':undefined} onClick={()=>navigateTo('/assigned')}>Мне назначено <b>{assignedCount}</b></button>
        <button className={page==='list'&&view==='mine'?'active':''} aria-current={page==='list'&&view==='mine'?'page':undefined} onClick={()=>navigateTo('/mine')}>Созданные мной</button>
        <button className={page==='list'&&view==='overdue'?'active':''} aria-current={page==='list'&&view==='overdue'?'page':undefined} onClick={()=>navigateTo('/overdue')}>Просрочено <b>{overdueCount}</b></button>
        {me.is_admin && <button className={page==='users'?'active':''} aria-current={page==='users'?'page':undefined} onClick={()=>navigate('users')}>Пользователи</button>}
        <button className={'mobile-profile-link'+(page==='profile'?' active':'')} aria-current={page==='profile'?'page':undefined} onClick={()=>navigate('profile')}>Профиль</button>
      </nav>
      <button className="sidebar-foot" onClick={()=>navigate('profile')} title="Профиль" aria-label={`Профиль: ${me.full_name}`}><span className="avatar">{me.full_name?.slice(0,1).toUpperCase()}</span><span className="user-meta"><strong>{me.full_name}</strong><small>{me.is_admin?'Администратор':'Пользователь'}</small></span></button>
    </header>
    <div className="main-area">
      {unreadCount>0 && <header className="topbar"><div className="topbar-right"><span className="new-indicator">Новых для вас: {unreadCount}</span></div></header>}
      <main className="content">
        {error && <div className="alert" role="alert">{error}<button type="button" aria-label="Закрыть сообщение" onClick={()=>setError('')}>×</button></div>}
        {page==='list' && <>
          <div className="list-actions"><button className="primary" onClick={()=>navigate('new')}>Новое поручение</button></div>
          {view==='all' && <div className="stats" role="group" aria-label="Показатели поручений"><div className="stat"><span>Всего поручений</span><strong>{overview.length}</strong></div><div className="stat"><span>В работе</span><strong>{activeCount}</strong></div><div className="stat"><span>Новые для вас</span><strong>{unreadCount}</strong></div><div className="stat"><span>Просрочено</span><strong>{overdueCount}</strong></div></div>}
          <section className="panel task-panel"><div className="panel-top"><div><h2>Список поручений</h2><p>{listLoading?'Загрузка…':view==='all'?`${listTasks.length} из ${overview.length}`:`Найдено: ${listTasks.length}`}</p></div><button className="secondary" onClick={exportExcel}>Выгрузить в Excel</button></div>
            <div className="filters"><input aria-label="Поиск по названию или номеру" placeholder="Поиск по названию или номеру" value={filters.q} onChange={e=>setFilter('q',e.target.value)}/><select aria-label="Фильтр по статусу" value={filters.status} onChange={e=>setFilter('status',e.target.value)}><option value="">Все статусы</option>{Object.entries(STATUS).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><select aria-label="Фильтр по типу" value={filters.type} onChange={e=>setFilter('type',e.target.value)}><option value="">Все типы</option>{Object.entries(TYPE).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><select aria-label="Фильтр по автору" value={view==='mine'?String(me.id):filters.author_id} disabled={view==='mine'} onChange={e=>setFilter('author_id',e.target.value)}><option value="">Все авторы</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select><select aria-label="Фильтр по исполнителю" value={filters.executor_id} onChange={e=>setFilter('executor_id',e.target.value)}><option value="">Все исполнители</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select><label className="check"><input type="checkbox" checked={view==='overdue'||filters.overdue} disabled={view==='overdue'} onChange={e=>setFilter('overdue',e.target.checked)}/> Просроченные</label></div>
            <div className="list-results">{listLoading?<div className="empty">Загрузка поручений…</div>:<>
              <div className="table-wrap"><table><thead><tr><th>ПОРУЧЕНИЕ</th><th>ТИП</th><th>СТАТУС</th><th>АВТОР</th><th>ИСПОЛНИТЕЛЬ</th><th>СОЗДАНО</th><th>ПЛАНОВЫЙ СРОК</th></tr></thead><tbody>{listTasks.map(t=><tr key={t.id} onClick={()=>navigate('detail',t.id)} className={t.unread?'unread-row':''}><td><button type="button" className="task-link" onClick={e=>{e.stopPropagation();navigate('detail',t.id)}} aria-label={`Открыть поручение №${t.id}: ${t.title}`}><span className="task-name">{t.unread && <i className="unread-dot" aria-hidden="true"/>}{t.title}</span><span className="task-sub">№{t.id}</span></button></td><td><span className={'type type-'+t.type}>{TYPE[t.type]}</span></td><td><span className={'status status-'+t.status}>{STATUS[t.status]}</span></td><td>{t.author?.full_name||'—'}</td><td>{t.executor?.full_name||'—'}</td><td><time dateTime={t.created_at}>{fmt(t.created_at)}</time></td><td className={t.overdue?'overdue-text':''}><time dateTime={t.due_at}>{fmt(t.due_at)}</time></td></tr>)}</tbody></table></div>
              <ul className="task-cards">{listTasks.map(t=><li key={t.id}><button type="button" className={'task-card'+(t.unread?' unread-row':'')} onClick={()=>navigate('detail',t.id)}><span className="visually-hidden">Открыть поручение </span><span className="task-card-name">{t.unread && <i className="unread-dot" aria-hidden="true"/>}{t.title}</span><span className="task-card-badges"><span className={'status status-'+t.status}>{STATUS[t.status]}</span><span className={'type type-'+t.type}>{TYPE[t.type]}</span></span><span className="task-card-keyfields"><span><small>Плановый срок</small><time dateTime={t.due_at} className={t.overdue?'overdue-text':''}>{fmt(t.due_at)}</time></span><span><small>Исполнитель</small><strong>{t.executor?.full_name||'—'}</strong></span></span><span className="task-card-meta"><span>№{t.id}</span><span>Автор: {t.author?.full_name||'—'}</span><span>Создано: <time dateTime={t.created_at}>{fmt(t.created_at)}</time></span></span></button></li>)}</ul>
              {listTasks.length===0 && <div className="empty">Поручений по выбранным условиям нет.</div>}
            </>}</div>
          </section>
        </>}
        {page==='new' && <TaskForm users={users} onDone={(task,warning)=>{refresh();navigate('detail',task.id);if(warning)setError(warning)}} onCancel={()=>navigate('list')} />}
        {page==='detail' && <Detail key={selected} id={selected} me={me} users={users} onBack={()=>{refresh();if(route.backPath)history.back();else navigateTo('/')}} onChanged={refresh} onError={e=>setError(e.message)} showToast={showToast}/>}
        {page==='users' && me.is_admin && <Users users={users} me={me} onChanged={refresh} onError={e=>setError(e.message)} onClearError={()=>setError('')} showToast={showToast}/>}
        {page==='profile' && <Profile me={me} logout={logout} showToast={showToast} onUserChange={setMe}/>}
      </main>
    </div>
    {toast && <div className="toast">{toast}</div>}
  </div>
}

function Login({onLogin}) {
  const [username,setUsername]=useState(''), [password,setPassword]=useState(''), [error,setError]=useState(''), [busy,setBusy]=useState(false)
  async function submit(e){e.preventDefault();setBusy(true);setError('');try{onLogin(await api('/sessions',{method:'POST',body:{username,password}}))}catch(err){setError(err.message)}finally{setBusy(false)}}
  return <div className="login-screen"><div className="login-side"><form className="login-card" onSubmit={submit}><div className="login-logo">Поручения</div><h2>Вход в систему</h2>{error && <div className="alert">{error}</div>}<label>Логин<input autoComplete="username" value={username} onChange={e=>setUsername(e.target.value)} required/></label><label>Пароль<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} required/></label><button className="primary wide" disabled={busy}>{busy?'Вход…':'Войти'}</button></form></div></div>
}

function TaskForm({users,onDone,onCancel,initial=null,onSave=null}) {
  const [form,setForm]=useState(initial ? {title:initial.title,description:initial.description,type:initial.type,executor_id:String(initial.executor?.id),reviewer_id:String(initial.reviewer?.id||''),due_date:formatDate(localInput(initial.due_at).slice(0,10)),due_time:localInput(initial.due_at).slice(11,16),visibility:initial.visibility} : {title:'',description:'',type:'important',executor_id:'',reviewer_id:'',due_date:'',due_time:'',visibility:'public'})
  const [files,setFiles]=useState([]), [busy,setBusy]=useState(false), [error,setError]=useState('')
  const set=(key,value)=>setForm({...form,[key]:value})
  function addFiles(e) {
    const selected = Array.from(e.target.files || [])
    e.target.value = ''
    const oversized = selected.find(file => file.size > MAX_FILE_SIZE)
    if (oversized) {setError(`Файл «${oversized.name}» больше 25 МБ`);return}
    setError('')
    setFiles(previous => [...previous, ...selected.filter(file => !previous.some(item => item.name===file.name && item.size===file.size && item.lastModified===file.lastModified))])
  }
  async function submit(e) {
    e.preventDefault()
    if (!parseDate(form.due_date)) {setError('Введите плановую дату в формате ДД.ММ.ГГГГ');return}
    if (form.due_time && !parseTime(form.due_time)) {setError('Введите время в формате ЧЧ:ММ от 00:00 до 23:59');return}
    setBusy(true)
    setError('')
    try {
      const {due_date,due_time,...fields}=form
      const payload={...fields,executor_id:Number(form.executor_id),reviewer_id:form.reviewer_id?Number(form.reviewer_id):null,due_at:dueIso(due_date,due_time)}
      const task=await api(initial?`/tasks/${initial.id}`:'/tasks',{method:initial?'PATCH':'POST',body:payload})
      const failed=[]
      for (const file of files) {
        try {
          const body=new FormData()
          body.append('upload',file)
          await api(`/tasks/${task.id}/files`,{method:'POST',body})
        } catch (err) {failed.push(`${file.name}: ${err.message}`)}
      }
      const warning=failed.length?`Некоторые файлы не загрузились: ${failed.join('; ')}. Повторите загрузку при редактировании поручения.`:''
      if (initial) onSave(task,warning)
      else onDone(task,warning)
    } catch(err) {setError(err.message)} finally {setBusy(false)}
  }
  return <>
    <div className="heading-row"><div><h1>{initial?'Изменить поручение':'Создать поручение'}</h1><p>Укажите исполнителя, срок и необходимые детали.</p></div></div>
    <form className="panel form-panel" onSubmit={submit}>
      {error&&<div className="alert">{error}</div>}
      <div className="form-grid">
        <label className="full">Название поручения <span>*</span><input value={form.title} onChange={e=>set('title',e.target.value)} placeholder="Например, подготовить отчёт за декабрь" required maxLength={250}/></label>
        <label>Исполнитель <span>*</span><select value={form.executor_id} onChange={e=>set('executor_id',e.target.value)} required><option value="">Выберите исполнителя</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select></label>
        <label>Проверяющий<select value={form.reviewer_id} onChange={e=>set('reviewer_id',e.target.value)}><option value="">Без проверки</option>{users.filter(u=>u.is_active).map(u=><option key={u.id} value={u.id}>{u.full_name}</option>)}</select></label>
        <label>Тип поручения <span>*</span><select value={form.type} onChange={e=>set('type',e.target.value)}>{Object.entries(TYPE).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <div className="due-fields"><label>Плановая дата выполнения <span>*</span><input type="text" inputMode="numeric" autoComplete="off" placeholder="ДД.ММ.ГГГГ" maxLength={10} value={form.due_date} onChange={e=>set('due_date',maskDate(e.target.value))} required/></label><label>Время<input type="text" inputMode="numeric" autoComplete="off" placeholder="ЧЧ:ММ" maxLength={5} value={form.due_time} onChange={e=>set('due_time',maskTime(e.target.value))}/></label></div>
        <label className="full">Описание<textarea rows="6" value={form.description} onChange={e=>set('description',e.target.value)} placeholder="Что требуется сделать, ожидаемый результат, важные детали…"/></label>
        <label className="full">Доступ<select value={form.visibility} onChange={e=>set('visibility',e.target.value)}><option value="public">Видно всем пользователям</option><option value="private">Только участникам и администратору</option></select></label>
        <div className="full task-files-field"><label>Файлы <small>до 25 МБ каждый</small><input type="file" multiple onChange={addFiles} disabled={busy}/></label>{initial?.files?.length>0&&<div className="existing-files">{initial.files.map(file=><a key={file.id} href={`/api/tasks/${initial.id}/files/${file.id}`}>{file.filename}</a>)}</div>}{files.length>0&&<ul className="selected-files">{files.map((file,index)=><li key={`${file.name}-${file.size}-${file.lastModified}`}><span>{file.name} · {humanSize(file.size)}</span><button type="button" className="secondary" onClick={()=>setFiles(previous=>previous.filter((_,i)=>i!==index))} disabled={busy} aria-label={`Убрать файл ${file.name}`}>Убрать</button></li>)}</ul>}</div>
      </div>
      <div className="form-actions"><button type="button" className="secondary" onClick={onCancel} disabled={busy}>Отмена</button><button className="primary" disabled={busy}>{busy?(initial?'Сохранение…':'Создание и загрузка…'):initial?'Сохранить изменения':'Создать поручение'}</button></div>
    </form>
  </>
}

function Detail({id,me,users,onBack,onChanged,onError,showToast}) {
  const [task,setTask]=useState(null), [tab,setTab]=useState('comments'), [comment,setComment]=useState(''), [commentFiles,setCommentFiles]=useState([]), [commentError,setCommentError]=useState(''), [edit,setEdit]=useState(false), [busy,setBusy]=useState(false), [reason,setReason]=useState(''), [requestDate,setRequestDate]=useState(''), [requestTime,setRequestTime]=useState(''), [requestReason,setRequestReason]=useState(''), [newExecutor,setNewExecutor]=useState('')
  async function load(mark=false){try{const data=await api(`/tasks/${id}`);setTask(data);if(mark && data.unread){await api(`/tasks/${id}/read-receipts/me`,{method:'PUT'});const fresh=await api(`/tasks/${id}`);setTask(fresh);onChanged()}}catch(e){onError(e)}}
  useEffect(()=>{load(true)},[id])
  async function action(path,body,method='POST'){setBusy(true);try{await api(`/tasks/${id}${path?'/'+path:''}`,{method,body});await load();onChanged();showToast('Изменения сохранены')}catch(e){onError(e)}finally{setBusy(false)}}
  function addCommentFiles(e){
    const selected=Array.from(e.target.files||[])
    e.target.value=''
    if(selected.some(file=>file.size>MAX_FILE_SIZE)){setCommentError('Размер каждого файла не должен превышать 25 МБ');return}
    setCommentError('')
    setCommentFiles(previous=>[...previous,...selected])
  }
  async function addComment(e){
    e.preventDefault()
    if(!comment.trim()&&!commentFiles.length)return
    setBusy(true)
    setCommentError('')
    try{
      if(commentFiles.length){
        const body=new FormData()
        body.append('body',comment.trim())
        for(const file of commentFiles)body.append('uploads',file)
        await api(`/tasks/${id}/comments/with-files`,{method:'POST',body})
      }else await api(`/tasks/${id}/comments`,{method:'POST',body:{body:comment.trim()}})
      setComment('')
      setCommentFiles([])
      await load()
      onChanged()
    }catch(error){setCommentError(error.message)}finally{setBusy(false)}
  }
  async function removeTask(){
    if(!window.confirm(`Удалить поручение №${id} «${task.title}» вместе с комментариями, историей и файлами? Это действие нельзя отменить.`))return
    setBusy(true)
    try{await api(`/tasks/${id}`,{method:'DELETE'});onBack();showToast('Поручение удалено')}
    catch(e){onError(e);setBusy(false)}
  }
  if(!task)return <div className="loading-panel">Загрузка поручения…</div>
  const isAuthor=task.author?.id===me.id, isExec=task.executor?.id===me.id, isReviewer=task.reviewer?.id===me.id, canEdit=isAuthor
  const active=!['done','cancelled'].includes(task.status)
  if(edit)return <TaskForm users={users} initial={task} onSave={(_,warning)=>{setEdit(false);load();onChanged();if(warning)showToast(warning)}} onCancel={()=>setEdit(false)}/>
  return <><button className="back" onClick={onBack}>К списку поручений</button><div className="detail-head"><div><span className="task-id">Поручение №{task.id}</span><h1>{task.title}</h1><div className="head-badges"><span className={'status status-'+task.status}>{STATUS[task.status]}</span><span className={'type type-'+task.type}>{TYPE[task.type]}</span>{task.overdue&&<span className="overdue-pill">Просрочено</span>}{task.visibility==='private'&&<span className="private-pill">Закрытый доступ</span>}</div></div><div className="detail-actions">{canEdit&&active&&<button className="secondary" onClick={()=>setEdit(true)}>Изменить</button>}{active&&isExec&&['new','read'].includes(task.status)&&<button className="primary" disabled={busy} onClick={()=>action('',{status:'in_progress'},'PATCH')}>Принять в работу</button>}{active&&isExec&&task.status==='in_progress'&&task.reviewer&&<button className="primary" disabled={busy} onClick={()=>action('',{status:'review'},'PATCH')}>Отправить на проверку</button>}{active&&isExec&&task.status==='in_progress'&&!task.reviewer&&<button className="primary" disabled={busy} onClick={()=>action('',{status:'done'},'PATCH')}>Завершить</button>}{task.status==='review'&&isReviewer&&<><button className="secondary" disabled={busy} onClick={()=>action('',{status:'in_progress'},'PATCH')}>Вернуть на доработку</button><button className="primary" disabled={busy} onClick={()=>action('',{status:'done'},'PATCH')}>Подтвердить выполнение</button></>}{['done','cancelled'].includes(task.status)&&isAuthor&&<button className="primary" onClick={()=>action('',{status:'in_progress'},'PATCH')}>Возобновить</button>}</div></div>
    <div className="detail-grid"><div className="detail-main"><section className="panel description-panel"><h2>Описание</h2><p className="description-text">{task.description||'Описание не добавлено.'}</p></section><section className="panel files-panel"><div className="section-title"><h2>Файлы <span>{task.files.length}</span></h2></div>{task.files.length?task.files.map(f=><a className="file-row" key={f.id} href={`/api/tasks/${id}/files/${f.id}`}><span><strong>{f.filename}</strong><small>{humanSize(f.size)} · {f.uploaded_by?.full_name} · {fmt(f.created_at)}</small></span></a>):<div className="muted">Файлов пока нет. Максимальный размер — 25 МБ.</div>}</section><section className="panel activity-panel"><div className="tabs"><button className={tab==='comments'?'selected':''} onClick={()=>setTab('comments')}>Комментарии <span>{task.comments.length}</span></button><button className={tab==='history'?'selected':''} onClick={()=>setTab('history')}>История <span>{task.history.length}</span></button></div>{tab==='comments'?<><div className="feed">{task.comments.length?task.comments.map(c=><div className="feed-item" key={c.id}><div className="avatar small">{c.author?.full_name.slice(0,1)}</div><div><div className="feed-meta"><strong>{c.author?.full_name}</strong><span>{fmt(c.created_at)}</span></div><p>{c.body}</p>{c.files?.length>0&&<div className="comment-attachments">{c.files.map(file=><a key={file.id} href={`/api/tasks/${id}/comments/${c.id}/files/${file.id}`}>{file.filename} · {humanSize(file.size)}</a>)}</div>}</div></div>):<div className="muted">Комментариев пока нет.</div>}</div><form className="comment-form" onSubmit={addComment}>{commentError&&<div className="alert">{commentError}</div>}<textarea value={comment} onChange={e=>setComment(e.target.value)} placeholder="Напишите комментарий…" rows="3"/><label className="comment-file-field">Прикрепить файлы<input type="file" multiple onChange={addCommentFiles} disabled={busy}/></label>{commentFiles.length>0&&<ul className="selected-files comment-selected-files">{commentFiles.map((file,index)=><li key={`${file.name}-${file.size}-${index}`}><span>{file.name} · {humanSize(file.size)}</span><button type="button" className="secondary" onClick={()=>setCommentFiles(previous=>previous.filter((_,i)=>i!==index))} disabled={busy} aria-label={`Убрать файл ${file.name}`}>Убрать</button></li>)}</ul>}<button className="primary" disabled={busy||(!comment.trim()&&!commentFiles.length)}>{busy?"Отправка…":"Отправить комментарий"}</button></form></>:<div className="feed">{task.history.map(h=><div className="history-item" key={h.id}><span className="history-dot"/><div><strong>{h.actor?.full_name||'Система'}</strong> {eventLabel(h)}{h.kind==='edited'&&<ul className="history-changes">{Object.entries(h.details||{}).map(([field,change])=><li key={field}>{historyField(field)}: {historyValue(field,change.from,users)} → {historyValue(field,change.to,users)}</li>)}</ul>}<small>{fmt(h.created_at)}</small></div></div>)}</div>}</section></div>
    <aside className="detail-side"><section className="panel info-panel"><h2>Информация</h2><Info label="Автор" value={task.author?.full_name}/><Info label="Исполнитель" value={task.executor?.full_name}/><Info label="Проверяющий" value={task.reviewer?.full_name||'Не назначен'}/><div className="separator"/><Info label="Создано" value={fmt(task.created_at)}/><Info label="Плановый срок" value={fmt(task.due_at)} danger={task.overdue}/><Info label="Фактически выполнено" value={fmt(task.completed_at)}/></section>
      {active&&(canEdit)&&<section className="panel side-panel"><h2>Управление</h2><label className="field-label">Причина отмены<textarea rows="2" value={reason} onChange={e=>setReason(e.target.value)} placeholder="Укажите причину…"/></label><button className="danger-button" onClick={()=>action('',{status:'cancelled',cancel_reason:reason},'PATCH')}>Отменить поручение</button></section>}
      {me.is_admin&&<section className="panel side-panel"><h2>Администрирование</h2><p className="muted">Удаление поручения из базы вместе с комментариями, историей и файлами.</p><button className="danger-button" disabled={busy} onClick={removeTask}>Удалить поручение</button></section>}
      {active&&isAuthor&&task.status!=='review'&&<section className="panel side-panel"><h2>Передать исполнителю</h2><p className="muted">Статус сохранится, новый исполнитель получит уведомление в Telegram.</p><label className="field-label">Новый исполнитель<select value={newExecutor} onChange={e=>setNewExecutor(e.target.value)}><option value="">Выберите сотрудника</option>{users.filter(u=>u.is_active&&u.id!==task.executor?.id).map(u=><option value={u.id} key={u.id}>{u.full_name}</option>)}</select></label><button className="secondary wide" disabled={!newExecutor||busy} onClick={async()=>{setBusy(true);try{await api(`/tasks/${id}`,{method:'PATCH',body:{executor_id:Number(newExecutor)}});setNewExecutor('');await load();onChanged();showToast('Исполнитель изменён')}catch(e){onError(e)}finally{setBusy(false)}}}>Передать поручение</button></section>}
      {active&&isExec&&task.status!=='review'&&<section className="panel side-panel"><h2>Перенос срока</h2><p className="muted">Отправьте автору новый срок и причину.</p><div className="request-date-fields"><label className="field-label">Новая дата<input type="text" inputMode="numeric" autoComplete="off" placeholder="ДД.ММ.ГГГГ" maxLength={10} value={requestDate} onChange={e=>setRequestDate(maskDate(e.target.value))}/></label><label className="field-label">Время<input type="text" inputMode="numeric" autoComplete="off" placeholder="ЧЧ:ММ" maxLength={5} value={requestTime} onChange={e=>setRequestTime(maskTime(e.target.value))}/></label><small className="due-hint">Введите только цифры: разделители появятся автоматически. Без времени — 23:59 выбранного дня.</small></div><label className="field-label">Причина<textarea rows="2" value={requestReason} onChange={e=>setRequestReason(e.target.value)}/></label><button className="secondary wide" disabled={!parseDate(requestDate)||(requestTime&&!parseTime(requestTime))||!requestReason.trim()} onClick={()=>{action('deadline-requests',{proposed_due_at:dueIso(requestDate,requestTime),reason:requestReason});setRequestDate('');setRequestTime('');setRequestReason('')}}>Запросить перенос</button></section>}
      {task.deadline_requests?.length>0&&<section className="panel side-panel"><h2>Запросы переноса</h2>{task.deadline_requests.map(r=><div className="request" key={r.id}><strong>{fmt(r.proposed_due_at)}</strong><small>{r.requester?.full_name} · {r.status==='pending'?'Ожидает решения':r.status==='approved'?'Одобрен':'Отклонён'}</small><p>{r.reason}</p>{r.status==='pending'&&isAuthor&&<div className="request-actions"><button className="secondary" onClick={()=>action(`deadline-requests/${r.id}`,{status:'rejected'},'PATCH')}>Отклонить</button><button className="primary" onClick={()=>action(`deadline-requests/${r.id}`,{status:'approved'},'PATCH')}>Одобрить</button></div>}</div>)}</section>}
    </aside></div></>
}

function Info({label,value,danger}){return <div className="info-row"><span>{label}</span><strong className={danger?'overdue-text':''}>{value}</strong></div>}
function eventLabel(h){const d=h.details||{};if(h.kind==='status')return `статус: ${STATUS[d.from]||d.from} → ${STATUS[d.to]||d.to}`;if(h.kind==='edited')return 'изменил поля: '+Object.keys(d).map(historyField).join(', ');if(h.kind==='created')return 'создал поручение';if(h.kind==='comment')return d.files?.length?'добавил комментарий с файлами: '+d.files.join(', '):'добавил комментарий';if(h.kind==='file_added')return `прикрепил файл ${d.filename}`;if(h.kind==='deadline_requested')return 'запросил перенос срока';if(h.kind==='deadline_decided')return d.decision==='approved'?'одобрил перенос срока':'отклонил перенос срока';if(h.kind==='deadline_changed')return 'изменил плановый срок';if(h.kind==='cancel_reason')return d.reason?`причина отмены: ${d.reason}`:'отменил без причины';return h.kind}

function historyField(field){return {title:'название',description:'описание',type:'тип',executor_id:'исполнитель',reviewer_id:'проверяющий',due_at:'плановый срок',visibility:'доступ'}[field]||field}
function historyValue(field,value,users){
  if(value===null||value===undefined||value==='')return '—'
  if(field==='due_at')return fmt(value)
  if(field==='type')return TYPE[value]||value
  if(field==='visibility')return value==='private'?'Закрытый доступ':'Открытый доступ'
  if(field==='executor_id'||field==='reviewer_id')return users.find(user=>user.id===value)?.full_name||`№${value}`
  return String(value)
}

function Users({users,me,onChanged,onError,onClearError,showToast}){
  const [form,setForm]=useState({username:'',full_name:'',password:'',is_admin:false})
  const [busy,setBusy]=useState(false),[deleting,setDeleting]=useState(null),[pendingDelete,setPendingDelete]=useState(null),[deleteError,setDeleteError]=useState('')
  async function submit(e){e.preventDefault();setBusy(true);try{await api('/users',{method:'POST',body:form});setForm({username:'',full_name:'',password:'',is_admin:false});onChanged()}catch(err){onError(err)}finally{setBusy(false)}}
  async function toggle(u){try{await api(`/users/${u.id}`,{method:'PATCH',body:{is_active:!u.is_active}});onChanged()}catch(err){onError(err)}}
  async function remove(u){
    setDeleting(u.id)
    setDeleteError('')
    try{await api(`/users/${u.id}`,{method:'DELETE'});setPendingDelete(null);onClearError();onChanged();showToast('Пользователь удалён')}
    catch(err){
      if(err.status===404){setPendingDelete(null);onClearError();onChanged();showToast('Пользователь уже удалён. Список обновлён.')}
      else setDeleteError(err.message)
    }finally{setDeleting(null)}
  }
  return <>
    <div className="heading-row"><div><h1>Пользователи</h1><p>Управляйте доступом сотрудников к системе.</p></div></div>
    <div className="users-grid">
      <section className="panel"><div className="panel-top"><h2>Сотрудники</h2><span className="muted">{users.length} всего</span></div>
        {users.map(u=><React.Fragment key={u.id}>
          <div className="user-row"><div className="avatar">{u.full_name.slice(0,1)}</div><div><strong>{u.full_name}</strong><small>@{u.username} · {u.is_admin?'администратор':'пользователь'} · Telegram {u.telegram_connected?'подключён':'не подключён'}</small></div><button className="secondary" disabled={deleting===u.id} onClick={()=>toggle(u)}>{u.is_active?'Отключить':'Включить'}</button>{u.id!==me.id&&<button className="danger-button" disabled={deleting===u.id} onClick={()=>{onClearError();setDeleteError('');setPendingDelete(pendingDelete===u.id?null:u.id)}}>{deleting===u.id?'Удаление…':'Удалить'}</button>}</div>
          {pendingDelete===u.id&&<div className="user-delete-confirm" role="group" aria-label={`Удаление пользователя ${u.full_name}`}><p>Удалить учётную запись «{u.full_name}»? Доступ и привязка Telegram будут удалены. История поручений сохранится.</p>{deleteError&&<p className="user-delete-error" role="alert">{deleteError}</p>}<div><button className="secondary" disabled={deleting===u.id} onClick={()=>{setPendingDelete(null);setDeleteError('')}}>Отмена</button><button className="danger-button" disabled={deleting===u.id} onClick={()=>remove(u)}>{deleting===u.id?'Удаление…':'Подтвердить удаление'}</button></div></div>}
        </React.Fragment>)}
      </section>
      <form className="panel create-user" onSubmit={submit}><h2>Новый пользователь</h2><label>Имя<input required value={form.full_name} onChange={e=>setForm({...form,full_name:e.target.value})}/></label><label>Логин<input required minLength={3} maxLength={80} value={form.username} onChange={e=>setForm({...form,username:e.target.value})}/></label><label>Пароль<input required minLength={10} type="password" value={form.password} onChange={e=>setForm({...form,password:e.target.value})}/></label><label className="check"><input type="checkbox" checked={form.is_admin} onChange={e=>setForm({...form,is_admin:e.target.checked})}/> Администратор</label><button className="primary wide" disabled={busy}>Создать пользователя</button></form>
    </div>
  </>
}

function Profile({me,logout,showToast,onUserChange}){
  const [link,setLink]=useState(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [copied,setCopied]=useState(false)

  useEffect(()=>{
    let active=true
    api('/sessions/current').then(data=>{if(active)onUserChange(data.user)}).catch(()=>{})
    return ()=>{active=false}
  },[])

  useEffect(()=>{
    if(!link)return
    let active=true
    const timer=setInterval(async()=>{
      try{
        const result=await api(`/messenger-links/${link.id}`)
        if(!active)return
        if(result.status==='connected'){
          const data=await api('/sessions/current')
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
    try{setLink(await api('/messenger-links',{method:'POST'}))}
    catch(err){setError(err.message)}
    finally{setBusy(false)}
  }

  async function copyCommand(){
    try{await navigator.clipboard.writeText(`/connect ${link.code}`);setCopied(true)}
    catch{setError('Не удалось скопировать команду. Введите её в чате вручную.')}
  }

  return <><div className="heading-row"><div><h1>Профиль</h1><p>Личная учётная запись и связь с мессенджером.</p></div></div><div className="profile-grid"><section className="panel profile-card"><div className="avatar large">{me.full_name.slice(0,1)}</div><h2>{me.full_name}</h2><p>@{me.username}</p><span className="status status-read">{me.is_admin?'Администратор':'Пользователь'}</span><button className="secondary wide" onClick={logout}>Выйти</button></section><section className="panel telegram-card"><h2>Telegram</h2><p>Подключите бота для получения поручений и подтверждения прочтения.</p><div className={'connection-state'+(me.telegram_connected?' connected':'')}>{me.telegram_connected?'Подключён':'Не подключён'}</div>{error&&<div className="alert">{error}</div>}<button className="primary" disabled={busy} onClick={connect}>{busy?'Получение кода…':me.telegram_connected?'Подключить другой чат':'Получить код подключения'}</button>{link&&<div className="link-box"><strong>Одноразовый код</strong><code className="telegram-code">{link.code}</code><p>Откройте бота и отправьте ему команду:</p><code className="telegram-command">/connect {link.code}</code><div className="telegram-link-actions"><a href={link.bot_url} target="_blank" rel="noreferrer">Открыть бота</a><button className="secondary" onClick={copyCommand}>{copied?'Скопировано':'Скопировать команду'}</button></div><small>Код действует 10 минут и может быть использован один раз. Статус обновится автоматически.</small></div>}</section></div></>
}

createRoot(document.getElementById('root')).render(<App />)
