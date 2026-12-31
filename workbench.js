(() => {
  const $wb = (selector, root=document) => root.querySelector(selector);
  const $$wb = (selector, root=document) => Array.from(root.querySelectorAll(selector));
  const state = { topicDirty:new Set(), topicSig:'', rateDirty:false, period:'month', tokenSource:'all', summaryText:'', summaryLoaded:false, projectNewsSelected:new Set(), selectedProjectId:'',
    lastUndo:[], backupLoaded:false, focus:null, focusTimer:0, notified:new Set(), searchTimer:0, notificationBusy:false,
    refreshing:false, helpOpen:false, helpReturnFocus:null };
  const escW = value => esc(value ?? '');
  const postW = async (path, body={}) => {
    const response = await fetch(path, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const result = await response.json().catch(()=>({ok:false,error:'服务器返回了无效内容。'}));
    if (!response.ok || result.ok === false) throw new Error(result.error || `请求失败（${response.status}）`);
    return result;
  };
  const safeLinkW = value => { try { const u=new URL(value,location.href); return ['http:','https:'].includes(u.protocol) ? u.href : ''; } catch(e){ return ''; } };
  const moneyW = value => Number(value||0).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:4});
  const dateTodayW = () => DATA?.today || new Date().toISOString().slice(0,10);
  const readFeatures = d => d?.features || {projects:[],captures:[],quickLinks:[],topics:[],settings:{}};
  const readPrefs = d => readFeatures(d).settings || {};
  const encHtml = value => escW(value);

  // ---- 轻量 Toast 提示（统一 success / error / info）----
  function toastHost(){
    let host=$wb('#wbToastHost');
    if(!host){host=document.createElement('div');host.id='wbToastHost';host.className='wb-toast-host';host.setAttribute('aria-live','polite');host.setAttribute('aria-atomic','false');document.body.appendChild(host);}
    return host;
  }
  function toast(message, type='info', duration=3200){
    const host=toastHost(), item=document.createElement('div');
    item.className='wb-toast wb-toast-'+(['success','error','info'].includes(type)?type:'info');
    item.textContent=String(message||'');
    item.title='点击关闭';
    host.appendChild(item);
    while(host.children.length>4)host.firstElementChild.remove();
    let done=false;
    const hide=()=>{if(done)return;done=true;item.classList.add('out');setTimeout(()=>item.remove(),180);};
    const timer=setTimeout(hide,Math.max(800,Number(duration)||3200));
    item.addEventListener('click',()=>{clearTimeout(timer);hide();});
    return item;
  }
  const failW = error => toast(error?.message || String(error || '操作失败'), 'error');
  window.wbToast = toast;

  async function loadSummary(){
    try { const result=await (await fetch('/api/workbench/summary',{cache:'no-store'})).json(); state.summaryText=result.text||''; }
    catch(error){ state.summaryText='简报暂时无法读取：'+error.message; }
    state.summaryLoaded=true; renderSummary();
  }
  function renderSummary(){ const box=$wb('#wbDailySummary'); if(box && state.summaryLoaded) box.textContent=state.summaryText; }
  function projectNews(project){
    if(Array.isArray(project?.linkedNews))return project.linkedNews;
    const byId=new Map((DATA?.allNews||[]).map(item=>[item.id,item]));
    return (project?.newsIds||[]).map(id=>byId.get(id)).filter(Boolean);
  }
  function projectStatus(project){
    const today=dateTodayW(), deadline=String(project?.deadline||'').slice(0,10), total=Number(project?.taskCount)||0, done=Number(project?.doneCount)||0;
    if(deadline&&deadline<today)return ['overdue','已逾期'];
    if(total&&done>=total)return ['done','已完成'];
    if(deadline){const left=Math.round((new Date(`${deadline}T12:00:00`)-new Date(`${today}T12:00:00`))/86400000);if(left<=7)return ['due','7 天内截止'];}
    return ['active','进行中'];
  }
  function renderProjectSummary(project, overview=null){
    const host=$wb('#wbProjectSummaryBody');if(!host)return;
    if(!project){host.innerHTML='<div class="empty"><b>项目摘要</b><br>选择项目后，这里会显示项目总结、下一步任务和关联资讯。<div class="toolbar"><button type="button" class="btn blue" data-project-new>新建第一个项目</button></div></div>';return;}
    const [status,statusLabel]=projectStatus(project), news=projectNews(project), tasks=(project.tasks||[]), openTasks=tasks.filter(item=>!item.done), summary=String(project.note||'').trim();
    const nextTasks=openTasks.slice(0,5).map(task=>`<button type="button" class="wb-project-summary-task" data-project-open-task="${escW(task.id)}" data-project-task-date="${escW(task.occurrenceDate||task.date||'')}"><span>${escW(task.title)}</span><small>${escW(task.date||'待安排')}</small></button>`).join('');
    const newsHtml=news.slice(0,5).map(item=>{const href=safeLinkW(item.url);return `<a class="wb-project-summary-news" href="${escW(href||'#')}" ${href?'target="_blank" rel="noopener"':''}><span>${escW(item.title||'未命名资讯')}</span><small>${escW(item.source||item.date||'')}</small></a>`;}).join('');
    const total=overview?.total ?? 1, active=overview?.active ?? (status==='done'?0:1), openCount=overview?.openCount ?? (Number(project.openCount)||0), dueSoon=overview?.dueSoonCount ?? (status==='due'?1:0);
    host.innerHTML=`<div class="wb-project-summary-overview"><span>本地项目 <b>${total}</b></span><span>进行中 <b>${active}</b></span><span>未完成任务 <b>${openCount}</b></span><span>7 天内截止 <b>${dueSoon}</b></span></div><div class="wb-project-summary-head"><div><div class="wb-project-summary-title"><h3>${escW(project.name)}</h3><span class="tag ${status==='overdue'?'high':status==='done'?'ok':''}">${statusLabel}</span></div><p class="hint">${project.deadline?'截止 '+escW(project.deadline):'未设置截止日期'}${project.folder?' · 工作区 '+escW(project.folder):''}</p></div><div class="toolbar"><button type="button" class="btn blue" data-project-edit="${escW(project.id)}">编辑项目</button><button type="button" class="btn" data-project-new>新建项目</button></div></div><div class="wb-project-summary-kpis"><div><span>任务</span><b>${Number(project.taskCount)||0}</b><small>未完成 ${Number(project.openCount ?? ((Number(project.taskCount)||0)-(Number(project.doneCount)||0)))||0}</small></div><div><span>完成进度</span><b>${Number(project.progress)||0}%</b><small>${Number(project.doneCount)||0} / ${Number(project.taskCount)||0} 已完成</small></div><div><span>关联资讯</span><b>${Number(project.newsCount)||0}</b><small>${project.missingNewsCount?`${project.missingNewsCount} 条已不可用`:'均可打开'}</small></div></div><div class="wb-project-summary-columns"><section><b>项目总结</b>${summary?`<p class="wb-project-summary-note">${escW(summary)}</p>`:'<p class="hint">还没有项目总结。点「编辑项目」补充目标、当前状态和下一步。</p>'}</section><section><b>下一步任务</b>${nextTasks||'<p class="hint">没有未完成的关联任务。可在项目卡片点「加任务」。</p>'}</section><section><b>关联资讯</b>${newsHtml||'<p class="hint">还没有可用的关联资讯。</p>'}${project.missingNewsCount?`<p class="hint">另有 ${project.missingNewsCount} 条历史关联资讯已不在本地资讯库。</p>`:''}</section></div></div>`;
  }
  function selectedProject(d){
    const rows=Array.isArray(d?.projects)?d.projects:[];
    if(!state.selectedProjectId){try{state.selectedProjectId=localStorage.getItem('wb-project-selected')||'';}catch(e){}}
    const selected=rows.find(item=>item.id===state.selectedProjectId)||rows[0]||null;
    state.selectedProjectId=selected?.id||'';
    if(state.selectedProjectId){try{localStorage.setItem('wb-project-selected',state.selectedProjectId);}catch(e){}}
    return selected;
  }
  function rememberProject(id){
    state.selectedProjectId=String(id||'');
    try{if(state.selectedProjectId)localStorage.setItem('wb-project-selected',state.selectedProjectId);else localStorage.removeItem('wb-project-selected');}catch(e){}
  }
  function renderScheduleProjectOptions(d){
    const select=$wb('#scProject');if(!select)return;
    const current=select.value;
    const rows=Array.isArray(d?.projects)?d.projects:[];
    select.innerHTML='<option value="">不关联项目</option>'+rows.map(project=>`<option value="${escW(project.id)}">${escW(project.name)}</option>`).join('');
    if(rows.some(project=>project.id===current))select.value=current;
  }
  window.renderScheduleProjectOptions=renderScheduleProjectOptions;
  function projectCard(project){
    const links=(project.links||[]).map(link=>{const href=safeLinkW(link.url);return href?`<a href="${escW(href)}" target="_blank" rel="noopener">${escW(link.label||href)} ↗</a>`:''}).join('');
    const linkedNews=projectNews(project).slice(0,8).map(item=>{const href=safeLinkW(item.url);return `<a href="${escW(href||'#')}" ${href?'target="_blank" rel="noopener"':''}>${escW(item.title)} ↗</a>`;}).join('');
    const tasks=(project.tasks||[]).slice(0,8).map(task=>`<div class="wb-task-row"><span>${escW(task.done?'✓':'○')} ${escW(task.title)}</span><span class="hint">${escW(task.date||'待安排')}</span></div>`).join('');
    const selected=project.id===state.selectedProjectId;
    const missing=project.missingNewsCount?` · ${project.missingNewsCount} 条资讯已不可用`:'';
    return `<article class="wb-project-card${selected?' is-selected':''}" data-project-card="${escW(project.id)}" aria-current="${selected?'true':'false'}"><div class="wb-project-head"><div><h3>${escW(project.name)}</h3><span class="hint">${project.taskCount||0} 项 · 完成 ${project.doneCount||0} · 截止 ${escW(project.deadline||'未设')} · 关联资讯 ${project.newsCount||0}${missing}</span></div><div class="toolbar"><button class="btn" type="button" data-project-select="${escW(project.id)}" aria-pressed="${selected?'true':'false'}">${selected?'已选中':'查看摘要'}</button><button class="btn" type="button" data-project-edit="${escW(project.id)}">编辑</button><button class="btn" type="button" data-project-task="${escW(project.id)}">加任务</button><button class="btn" type="button" data-project-delete="${escW(project.id)}">删除</button></div></div><div class="wb-progress"><i style="width:${Math.max(0,Math.min(100,Number(project.progress)||0))}%"></i></div>${project.note?`<p class="wb-project-note">${escW(project.note)}</p>`:'<p class="hint wb-project-note-empty">还没有项目总结。</p>'}${project.folder?`<p class="hint">工作区：${escW(project.folder)}</p>`:''}${links?`<div class="wb-project-links">${links}</div>`:''}${linkedNews?`<div class="wb-project-news"><b>关联资讯</b>${linkedNews}</div>`:''}${tasks?`<div>${tasks}</div>`:'<p class="hint">还没有关联日程。可用「加任务」创建并关联。</p>'}</article>`;
  }
  function renderProjects(d){
    const host=$wb('#wbProjects'); if(!host)return;
    const rows=d.projects||[];
    const selected=selectedProject(d);
    host.innerHTML=rows.length?rows.map(projectCard).join(''):'<div class="empty"><b>还没有本地项目</b><br>先建一个项目，再从项目卡片创建关联任务并补充项目总结。<div class="toolbar"><button type="button" class="btn blue" data-project-new>新建项目</button></div></div>';
    renderProjectSummary(selected,d.projectSummary);
  }
  function renderShortlist(d){
    const host=$wb('#wbShortlist'); if(!host)return;
    const rows=d.dailyShortlist||[];
    host.innerHTML=rows.length?rows.map(item=>{
      const href=safeLinkW(item.url), meta=[item.source,item.published||item.date,(item.topics||[]).join('、')].filter(Boolean).join(' · ');
      const title=href?`<a href="${escW(href)}" target="_blank" rel="noopener">${escW(item.title)} ↗</a>`:`<b>${escW(item.title)}</b>`;
      return `<article class="wb-short-item"><span class="score">${Number(item.score)||0}</span><div>${title}<small>${escW(meta)}${item.hits?.length?' · '+escW(item.hits.join(' / ')):''}</small></div><button class="btn" type="button" data-short-task="${escW(item.id)}">转成待办</button></article>`;
    }).join(''):'<div class="empty">今天还没有命中主题的文章。展开资讯侧栏里的主题订阅并试抓预览。</div>';
  }
  function renderCaptures(d){
    const host=$wb('#wbCaptures'); if(!host)return;
    const rows=(readFeatures(d).captures||[]).slice(0,30);
    host.innerHTML=rows.length?rows.map(item=>`<div class="wb-capture-row"><span style="flex:1;min-width:0;${item.done?'text-decoration:line-through;color:var(--dim)':''}">${escW(item.text)}</span><div class="toolbar"><button class="btn" type="button" data-capture-action="${item.done?'done':'done'}" data-capture-id="${escW(item.id)}">${item.done?'恢复':'完成'}</button><button class="btn" type="button" data-capture-task="${escW(item.id)}">转待办</button><button class="btn" type="button" data-capture-action="delete" data-capture-id="${escW(item.id)}">删除</button></div></div>`).join(''):'<p class="hint">收集内容会保存在本地，最多显示最近 30 条。</p>';
  }
  function renderQuickLinks(d){
    const links=readPrefs(d).quickLinks||[], list=$wb('#wbQuickLinksList'), input=$wb('#wbQuickLinks'); if(!list)return;
    if(input && document.activeElement!==input && !input.dataset.dirty) input.value=links.map(x=>`${x.name} | ${x.url}`).join('\n');
    list.innerHTML=links.length?`<div class="wb-quicklinks">${links.map(x=>{const href=safeLinkW(x.url);return href?`<a class="btn" href="${escW(href)}" target="_blank" rel="noopener">${escW(x.name)} ↗</a>`:''}).join('')}</div>`:'<p class="hint">还没有快捷链接。</p>';
  }
  function topicCard(topic, catalog){
    const sourceChecks=catalog.map(source=>`<label><input type="checkbox" data-topic-source="${escW(source.id)}" ${(topic.newsBuiltins||[]).includes(source.id)?'checked':''}> ${escW(source.name)}</label>`).join('');
    const last=topic.lastRun?`最近：${escW(topic.lastRun.at||'')} · ${topic.lastRun.count||0} 新增 / ${topic.lastRun.selected||0} 命中${topic.lastRun.success===0?' · 来源错误':''}`:'尚未抓取';
    return `<section class="wb-topic-card" data-topic-card="${escW(topic.id)}"><div class="wb-project-head"><label class="chk"><input type="checkbox" data-topic-enabled ${topic.enabled?'checked':''}><b><input type="text" data-topic-name maxlength="40" value="${escW(topic.name)}" aria-label="主题名称"></b></label><span class="wb-topic-run">${last}</span></div><div class="wb-topic-grid"><label>关注词（逗号分隔）<textarea data-topic-field="newsKeywords">${escW(topic.newsKeywords||'')}</textarea></label><label>排除词<textarea data-topic-field="newsExclude">${escW(topic.newsExclude||'')}</textarea></label><label>自定义 RSS / Atom<textarea data-topic-field="newsSources" placeholder="名称 | https://example.com/feed.xml">${escW(topic.newsSources||'')}</textarea></label><label>匹配方式<select data-topic-field="newsMatch"><option value="any" ${topic.newsMatch==='any'?'selected':''}>任一关注词</option><option value="all" ${topic.newsMatch==='all'?'selected':''}>全部关注词</option></select></label><label>检索范围<select data-topic-field="newsScope"><option value="both" ${topic.newsScope==='both'?'selected':''}>标题和摘要</option><option value="title" ${topic.newsScope==='title'?'selected':''}>仅标题</option></select></label><label>发布时间天数（0不限）<input type="number" min="0" max="30" data-topic-field="newsDays" value="${Number(topic.newsDays??7)}"></label><label>每次最多新增<input type="number" min="1" max="60" data-topic-field="newsLimit" value="${Number(topic.newsLimit||5)}"></label><label>每源上限<input type="number" min="1" max="30" data-topic-field="newsPerSource" value="${Number(topic.newsPerSource||3)}"></label><label class="chk"><input type="checkbox" data-topic-auto ${topic.newsAutoEnabled?'checked':''}>每天自动抓取</label><label>抓取时间<input type="time" data-topic-field="newsAutoTime" value="${escW(topic.newsAutoTime||'08:40')}"></label></div><div class="wb-topic-builtins">${sourceChecks}</div><div class="toolbar" style="margin-top:8px"><button class="btn blue" type="button" data-topic-save="${escW(topic.id)}">保存主题</button><button class="btn" type="button" data-topic-refresh="${escW(topic.id)}">现在抓取</button><button class="btn" type="button" data-topic-delete="${escW(topic.id)}">删除主题</button></div></section>`;
  }
  function renderTopics(d){
    const host=$wb('#wbTopics'); if(!host)return;
    const features=readFeatures(d), topics=features.topics||[], catalog=d.newsCatalog||[];
    const signature=JSON.stringify(topics);
    if(signature===state.topicSig && host.dataset.ready)return;
    const drafts=new Map();
    $$wb('[data-topic-card]',host).forEach(card=>{if(state.topicDirty.has(card.dataset.topicCard))drafts.set(card.dataset.topicCard,card.cloneNode(true));});
    host.innerHTML=topics.length?topics.map(topic=>topicCard(topic,catalog)).join(''):'<p class="hint">还没有主题订阅。</p>';
    drafts.forEach((card,id)=>host.querySelector(`[data-topic-card="${CSS.escape(id)}"]`)?.replaceWith(card));
    host.dataset.ready='1'; state.topicSig=signature;
  }
  function localDay(date){return `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;}
  function tokenDateRange(period, today){
    const end=new Date(`${today}T12:00:00`), start=new Date(end);
    if(period==='week') start.setDate(end.getDate()-((end.getDay()+6)%7));
    if(period==='month') start.setDate(1);
    return [localDay(start),today];
  }
  function rateForRow(row, rates){return rates[`${row.provider||''}\u001f${row.model||''}`]||rates[row.model||'']||null;}
  function tokenCost(row, rates){
    const rate=rateForRow(row,rates);
    if(!rate || !['input','output','cacheRead','cacheWrite'].every(key=>Object.hasOwn(rate,key)))return Number(row.cost)||0;
    const freshIn=Math.max(0,(Number(row.tin)||0)-(Number(row.cacheR)||0));
    return freshIn*(Number(rate.input)||0)/1e6+(Number(row.tout)||0)*(Number(rate.output)||0)/1e6+(Number(row.cacheR)||0)*(Number(rate.cacheRead)||0)/1e6+(Number(row.cacheW)||0)*(Number(rate.cacheWrite)||0)/1e6;
  }
  function renderTokens(d){
    const host=$wb('#wbTokenSummary'), periodInput=$wb('#wbTokenPeriod'), budgetInput=$wb('#wbMonthlyBudget'), sourceInput=$wb('#wbTokenSource'), sourceHint=$wb('#wbTokenSourceHint'); if(!host)return;
    const prefs=readPrefs(d), rates=prefs.modelRates||{};
    if(periodInput && document.activeElement!==periodInput && !periodInput.dataset.dirty) periodInput.value=prefs.tokenPeriod||state.period;
    state.period=periodInput?.value||state.period;
    if(budgetInput && document.activeElement!==budgetInput && !budgetInput.dataset.dirty) budgetInput.value=prefs.monthlyBudget||'';
    const sources=d.tokenSources||[];
    if(sourceInput && document.activeElement!==sourceInput){
      const selected=sourceInput.value||'all';
      const options=['<option value="all">全部来源</option>'].concat(sources.map(item=>`<option value="${escW(item.id)}">${escW(item.label)} · ${escW(item.status||'')}</option>`));
      const html=options.join('');
      if(sourceInput.dataset.options!==html){sourceInput.innerHTML=html;sourceInput.dataset.options=html;}
      if([...sourceInput.options].some(option=>option.value===selected))sourceInput.value=selected;
    }
    const sourceFilter=sourceInput?.value||'all';
    if(sourceHint){
      sourceHint.innerHTML=sources.length?sources.map(item=>`<span class="tag ${item.mode==='auto'?'ok':''}" title="${escW(item.description||'')}">${escW(item.label)} · ${escW(item.status||'')}</span>`).join(' ')+' <span style="margin-left:6px">自动来源只读；Claude/Codex 没有可靠本地 reader 时使用手动或导入。</span>':'来源目录暂时不可用。';
    }
    const [from,to]=tokenDateRange(state.period,dateTodayW());
    const rows=(d.tokenByModelDays||[]).filter(row=>row.date>=from&&row.date<=to&&(sourceFilter==='all'||row.sourceId===sourceFilter));
    const sums=rows.reduce((sum,row)=>{sum.fresh+=Number(row.fresh)||0;sum.tin+=Number(row.tin)||0;sum.tout+=Number(row.tout)||0;sum.cacheR+=Number(row.cacheR)||0;sum.cacheW+=Number(row.cacheW)||0;sum.cost+=tokenCost(row,rates);return sum;},{fresh:0,tin:0,tout:0,cacheR:0,cacheW:0,cost:0});
    const dayCount=new Set(rows.map(row=>row.date)).size, budget=Number(prefs.monthlyBudget)||0;
    const budgetHtml=state.period==='month'&&budget?`<div class="wb-budget"><i style="width:${Math.min(100,100*sums.cost/budget)}%"></i></div><span class="hint">预算使用 ${moneyW(sums.cost)} / ${moneyW(budget)} · ${Math.round(100*sums.cost/budget)}%</span>`:'';
    host.innerHTML=`<div class="wb-token-kpi"><span>${state.period==='day'?'今日':state.period==='week'?'本周':'本月'}真实新增 · ${dayCount} 天</span><b>${fmtBig(sums.fresh)}</b></div><div class="wb-token-kpi"><span>输入 / 输出</span><b>${fmtBig(sums.tin)} / ${fmtBig(sums.tout)}</b></div><div class="wb-token-kpi"><span>缓存读 / 写</span><b>${fmtBig(sums.cacheR)} / ${fmtBig(sums.cacheW)}</b></div><div class="wb-token-kpi"><span>费用估算</span><b>${moneyW(sums.cost)}</b></div>${budgetHtml?`<div class="wb-token-kpi" style="grid-column:1/-1"><span>本月预算</span>${budgetHtml}</div>`:''}`;
    const daily=new Map();
    rows.forEach(row=>daily.set(row.date,(daily.get(row.date)||0)+(Number(row.fresh)||0)));
    const days=[];let cursor=new Date(`${from}T12:00:00`),last=new Date(`${to}T12:00:00`);
    while(cursor<=last&&days.length<93){days.push(localDay(cursor));cursor.setDate(cursor.getDate()+1);}
    const maxDay=Math.max(1,...days.map(day=>daily.get(day)||0));
    const chart=$wb('#tokenBars');
    if(chart)chart.innerHTML=days.length?`<div class="wb-token-chart">${days.map(day=>{const amount=daily.get(day)||0;return `<div class="wb-token-day" title="${escW(day)} · ${fmtBig(amount)} Token"><i style="height:${Math.max(2,Math.round(amount/maxDay*70))}px"></i><span>${escW(day.slice(5))}</span></div>`;}).join('')}</div>`:'<p class="hint">所选范围没有 Token 记录。</p>';
    const table=$wb('#tokenBody');
    if(table){
      const byModel=new Map();
      for(const row of rows){const key=[row.sourceId||row.source,row.provider||'',row.model||''].join('\u001f');const item=byModel.get(key)||{...row,tin:0,tout:0,cacheR:0,cacheW:0,fresh:0,cost:0,turns:0};for(const field of ['tin','tout','cacheR','cacheW','fresh','turns'])item[field]+=(Number(row[field])||0);item.cost+=tokenCost(row,rates);byModel.set(key,item);}
      const grouped=[...byModel.values()].sort((a,b)=>b.fresh-a.fresh);
       table.innerHTML=grouped.length?`<div class="wb-token-table"><table><tr><th>来源 / 模型</th><th class="num">真实新增</th><th class="num">输入</th><th class="num">输出</th><th class="num">缓存读/写</th><th class="num">费用</th></tr>${grouped.map(row=>`<tr><td><b>${escW(row.source)}</b> <span class="tag ${row.sourceMode==='auto'?'ok':''}">${row.sourceMode==='auto'?'自动只读':row.sourceMode==='import'?'导入':'手动'}</span><div class="hint">${escW(row.provider?row.provider+' · ':'')}${escW(row.model||'未命名模型')}</div></td><td class="num">${fmtBig(row.fresh)}</td><td class="num">${fmtBig(row.tin)}</td><td class="num">${fmtBig(row.tout)}</td><td class="num">${fmtBig(row.cacheR)} / ${fmtBig(row.cacheW)}</td><td class="num">${moneyW(row.cost)}</td></tr>`).join('')}</table></div>`:'<div class="empty">所选范围还没有 Token 记录。</div>';
    }
    const monthRows=(d.tokenByModelDays||[]).filter(row=>row.date.startsWith(dateTodayW().slice(0,7)));
    const monthlySources=new Map();
    monthRows.forEach(row=>{const item=monthlySources.get(row.source)||{source:row.source,fresh:0,cost:0};item.fresh+=Number(row.fresh)||0;item.cost+=tokenCost(row,rates);monthlySources.set(row.source,item);});
    const overview=$wb('#ovTokBody');
    if(overview){const totals=[...monthlySources.values()].sort((a,b)=>b.fresh-a.fresh);overview.innerHTML=totals.length?`<table><tr><th>来源 · 本月</th><th class="num">真实新增</th><th class="num">费用</th></tr>${totals.map(row=>`<tr><td>${escW(row.source)}</td><td class="num"><b>${fmtBig(row.fresh)}</b></td><td class="num">${moneyW(row.cost)}</td></tr>`).join('')}</table>`:`<p class="hint">本月还没有 Token 记录。可在 Token 页手动补充。</p>`;}
    const trend=$wb('#ovTrendBody');
    if(trend){const trendDays=[];const dayEnd=new Date(`${dateTodayW()}T12:00:00`);for(let i=13;i>=0;i--){const day=new Date(dayEnd);day.setDate(day.getDate()-i);trendDays.push(localDay(day));}const trendTotals=new Map();(d.tokenByModelDays||[]).forEach(row=>{if(trendDays.includes(row.date))trendTotals.set(row.date,(trendTotals.get(row.date)||0)+(Number(row.fresh)||0));});const maxTrend=Math.max(1,...trendDays.map(day=>trendTotals.get(day)||0));trend.innerHTML=`<div class="wb-token-chart">${trendDays.map(day=>{const amount=trendTotals.get(day)||0;return `<div class="wb-token-day" title="${escW(day)} · ${fmtBig(amount)} Token"><i style="height:${Math.max(2,Math.round(amount/maxTrend*70))}px"></i><span>${escW(day.slice(5))}</span></div>`;}).join('')}</div>`;}
    const rateHost=$wb('#wbRateList');
    if(rateHost&&!state.rateDirty&&document.activeElement?.closest('#wbRateList')==null){
      const models=new Map();
      for(const row of d.tokenByModelDays||[]){if(row.source==='OpenCode'||row.source==='Command Code'){const key=`${row.provider||''}\u001f${row.model||''}`;models.set(key,{provider:row.provider||'',model:row.model||''});}}
      const known=new Set(models.keys());
      Object.keys(rates).forEach(key=>{if(key.includes('\u001f')){const [provider,model]=key.split('\u001f');if(model&&!known.has(key))models.set(key,{provider,model});}else if(key&&!known.has(`\u001f${key}`))models.set(`\u001f${key}`,{provider:'',model:key});});
       rateHost.innerHTML=models.size?[...models.entries()].sort((a,b)=>a[1].model.localeCompare(b[1].model)).slice(0,100).map(([key,item])=>{const configured=rates[key]||rates[item.model]||{}, label=(item.provider?item.provider+' · ':'')+item.model;return `<div class="wb-rate-row" data-rate-key="${escW(key)}" data-rate-model="${escW(item.model)}"><b title="${escW(label)}">${escW(label)}</b>${[['input','输入'],['output','输出'],['cacheRead','缓存读'],['cacheWrite','缓存写']].map(([field,name])=>`<label>${name}<input type="number" min="0" step="any" data-rate-field="${field}" value="${configured[field]??''}" aria-label="${escW(label)} ${name}单价"></label>`).join('')}</div>`;}).join(''):'<p class="hint">检测到模型用量后，可在这里设置每百万 Token 单价。</p>';
     }
    const ledgerHost=$wb('#ledgerBody');
    if(ledgerHost){
      const records=(d.tokenRecords||d.ledger||[]).filter(row=>sourceFilter==='all'||row.sourceId===sourceFilter).slice().sort((a,b)=>String(b.updatedAt||b.createdAt||'').localeCompare(String(a.updatedAt||a.createdAt||''))).slice(0,30);
      ledgerHost.innerHTML=records.length?`<h3 style="margin:0 0 8px;font-size:14px">手动 / 导入记录（最近 ${records.length} 条）</h3><div class="wb-token-table"><table><tr><th>日期</th><th>来源 / 模型</th><th>输入</th><th>输出</th><th>真实新增</th><th></th></tr>${records.map(row=>`<tr><td style="white-space:nowrap">${escW(row.date)}</td><td><b>${escW(row.sourceName||row.platform||'其他')}</b> <span class="tag">${row.sourceMode==='import'?'导入':'手动'}</span><div class="hint">${escW(row.provider?row.provider+' · ':'')}${escW(row.model||'未命名模型')}</div></td><td class="num">${fmtBig(row.tokenIn)}</td><td class="num">${fmtBig(row.tokenOut)}</td><td class="num"><b>${fmtBig(row.fresh??row.tokensTotal)}</b></td><td style="white-space:nowrap"><button class="btn" type="button" data-token-edit="${escW(row.id)}" style="padding:3px 7px;font-size:12px">编辑</button> <button class="btn" type="button" data-ledger-del="${escW(row.id)}" style="padding:3px 7px;font-size:12px">删</button></td></tr>`).join('')}</table></div>`:'<p class="hint">当前来源没有手动 / 导入记录。自动来源只读，不会出现在这里。</p>';
    }
  }
  function applyTheme(d){
    const enabled=!!readPrefs(d).darkMode;
    document.body.dataset.theme=enabled?'dark':'light';
    const toggle=$wb('#wbDarkMode'); if(toggle&&document.activeElement!==toggle)toggle.checked=enabled;
    const notices=$wb('#wbNotifications');if(notices&&document.activeElement!==notices)notices.checked=!!readPrefs(d).notifications;
  }
  function renderWorkbench(d){
    if(!d)return;
    renderScheduleProjectOptions(d);renderProjects(d);renderShortlist(d);renderCaptures(d);renderQuickLinks(d);renderTopics(d);renderTokens(d);applyTheme(d);renderSummary();syncBatchBar();checkNotifications(d);
  }
  window.renderWorkbench=renderWorkbench;

  function setProjectForm(project){
    const form=$wb('#wbProjectForm');if(!form)return;
    rememberProject(project?.id||'');
    renderProjectSummary(project||null);
    form.hidden=false;state.projectNewsSelected=new Set((project?.newsIds||[]).map(String));$wb('#wbProjectId').value=project?.id||'';$wb('#wbProjectName').value=project?.name||'';$wb('#wbProjectFolder').value=project?.folder||'';$wb('#wbProjectDeadline').value=project?.deadline||'';$wb('#wbProjectNote').value=project?.note||'';$wb('#wbProjectLinks').value=(project?.links||[]).map(x=>`${x.label||''} | ${x.url}`).join('\n');$wb('#wbProjectNewsSearch').value='';$wb('#wbProjectHint').textContent='';renderProjectNewsPicker();$wb('#wbProjectName').focus();
  }
  function renderProjectNewsPicker(){
    const host=$wb('#wbProjectNewsList');if(!host)return;
    const selected=state.projectNewsSelected, query=($wb('#wbProjectNewsSearch')?.value||'').trim().toLocaleLowerCase();
    const articles=(DATA?.allNews||[]).filter(item=>!query||`${item.title||''} ${item.source||''}`.toLocaleLowerCase().includes(query)).slice(0,100);
    host.innerHTML=articles.length?articles.map(item=>`<label class="wb-project-news-option"><input type="checkbox" data-project-news-id="${escW(item.id)}" ${selected.has(String(item.id))?'checked':''}><span>${escW(item.title)}</span><small>${escW(item.source||'')} · ${escW(item.date||'')}</small></label>`).join(''):'<p class="hint">没有匹配的资讯。请先在资讯侧栏抓取文章。</p>';
  }
  function parseLinks(text){return String(text||'').split(/\r?\n/).map(line=>line.trim()).filter(Boolean).map(line=>{const at=line.indexOf('|');return at<0?{label:line,url:line}:{label:line.slice(0,at).trim(),url:line.slice(at+1).trim()};});}
  $wb('#wbNewProject')?.addEventListener('click',()=>setProjectForm(null));
  $wb('#wbProjectCancel')?.addEventListener('click',()=>{$wb('#wbProjectForm').hidden=true;});
  $wb('#wbProjectSummary')?.addEventListener('click',event=>{
    const newProject=event.target.closest('[data-project-new]');
    const edit=event.target.closest('[data-project-edit]');
    const openTask=event.target.closest('[data-project-open-task]');
    if(newProject){setProjectForm(null);return;}
    if(edit){const project=(DATA?.projects||[]).find(item=>item.id===edit.dataset.projectEdit);if(project){rememberProject(project.id);setProjectForm(project);}return;}
    if(openTask){
      const id=openTask.dataset.projectOpenTask, day=openTask.dataset.projectTaskDate;
      if(typeof showPage==='function')showPage('sched');
      if(day&&typeof goScheduleDay==='function')goScheduleDay(day,true);
      if(id&&typeof schedEdit==='function')schedEdit(id);
    }
  });
  $wb('#wbProjectNewsList')?.addEventListener('change',event=>{
    const input=event.target.closest('[data-project-news-id]');if(!input)return;
    if(input.checked)state.projectNewsSelected.add(input.dataset.projectNewsId);else state.projectNewsSelected.delete(input.dataset.projectNewsId);
  });
  $wb('#wbProjectNewsSearch')?.addEventListener('input',()=>{
    renderProjectNewsPicker();
  });
  $wb('#wbProjectForm')?.addEventListener('submit',async event=>{
    event.preventDefault();const hint=$wb('#wbProjectHint');hint.textContent='保存中…';
    try{const result=await postW('/api/workbench/project/save',{id:$wb('#wbProjectId').value,name:$wb('#wbProjectName').value,folder:$wb('#wbProjectFolder').value,deadline:$wb('#wbProjectDeadline').value,note:$wb('#wbProjectNote').value,links:parseLinks($wb('#wbProjectLinks').value),newsIds:[...state.projectNewsSelected]});rememberProject(result.project?.id||state.selectedProjectId);$wb('#wbProjectForm').hidden=true;await loadData();toast('项目已保存','success');}
    catch(error){hint.textContent=error.message;toast(error.message,'error');}
  });
  $wb('#wbProjects')?.addEventListener('click',async event=>{
    const select=event.target.closest('[data-project-select]'), newProject=event.target.closest('[data-project-new]'), edit=event.target.closest('[data-project-edit]'), del=event.target.closest('[data-project-delete]'), task=event.target.closest('[data-project-task]');
    if(newProject){setProjectForm(null);return;}
    if(select){const project=(DATA?.projects||[]).find(item=>item.id===select.dataset.projectSelect);if(project){rememberProject(project.id);renderProjects(DATA||{});}return;}
    const project=(DATA?.projects||[]).find(item=>item.id===(edit?.dataset.projectEdit||del?.dataset.projectDelete||task?.dataset.projectTask));if(!project)return;
    if(edit){rememberProject(project.id);setProjectForm(project);return;}
    if(del){if(!confirm(`删除项目「${project.name}」？关联日程会保留。`))return;try{await postW('/api/workbench/project/delete',{id:project.id});await loadData();}catch(error){failW(error);}return;}
    const title=prompt('任务标题（将加入待办池）：');if(!title?.trim())return;
    try{await postW('/api/schedule/save',{title:title.trim(),backlog:true,kind:'point',priority:'mid',estimate:30,projectId:project.id});await loadData();}catch(error){failW(error);}
  });
  $wb('#wbCaptureAdd')?.addEventListener('click',async()=>{
    const input=$wb('#wbCaptureText'),text=input.value.trim();if(!text)return;
    try{await postW('/api/workbench/capture/save',{text});input.value='';await loadData();toast('已加入快速收集','success');}catch(error){failW(error);}
  });
  $wb('#wbCaptureText')?.addEventListener('keydown',event=>{if(event.key==='Enter'&&(event.ctrlKey||event.metaKey))$wb('#wbCaptureAdd').click();});
  $wb('#wbCaptures')?.addEventListener('click',async event=>{
    const action=event.target.closest('[data-capture-action]'), task=event.target.closest('[data-capture-task]'), id=action?.dataset.captureId||task?.dataset.captureTask;if(!id)return;
    if(task){const capture=(readFeatures(DATA).captures||[]).find(item=>item.id===id);if(!capture)return;try{await postW('/api/schedule/save',{title:capture.text.slice(0,60),note:capture.text,backlog:true,kind:'point',priority:'mid',estimate:30});await postW('/api/workbench/capture/update',{id,action:'done'});await loadData();}catch(error){failW(error);}return;}
    try{await postW('/api/workbench/capture/update',{id,action:action.dataset.captureAction});await loadData();}catch(error){failW(error);}
  });

  function topicPayload(card){
    const payload={id:card.dataset.topicCard,name:$wb('[data-topic-name]',card)?.value||'',enabled:$wb('[data-topic-enabled]',card)?.checked??false,newsBuiltins:$$wb('[data-topic-source]:checked',card).map(input=>input.dataset.topicSource),newsAutoEnabled:$wb('[data-topic-auto]',card)?.checked??false};
    $$wb('[data-topic-field]',card).forEach(input=>{payload[input.dataset.topicField]=['newsDays','newsLimit','newsPerSource'].includes(input.dataset.topicField)?Number(input.value):input.value;});return payload;
  }
  $wb('#wbTopics')?.addEventListener('input',event=>{const card=event.target.closest('[data-topic-card]');if(card&&event.target.matches('[data-topic-field],[data-topic-name]'))state.topicDirty.add(card.dataset.topicCard);});
  $wb('#wbTopics')?.addEventListener('change',event=>{const card=event.target.closest('[data-topic-card]');if(card&&event.target.matches('[data-topic-field],[data-topic-name],[data-topic-enabled],[data-topic-auto],[data-topic-source]'))state.topicDirty.add(card.dataset.topicCard);});
  $wb('#wbTopicAdd')?.addEventListener('click',async()=>{
    const name=prompt('订阅主题名称：');if(!name?.trim())return;
    try{await postW('/api/news/topic/save',{name:name.trim(),enabled:true,newsBuiltins:DATA?.newsSettings?.newsBuiltins||[],newsKeywords:name.trim(),newsExclude:'',newsMatch:'any',newsScope:'both',newsDays:7,newsLimit:5,newsPerSource:3,newsAutoEnabled:false,newsAutoTime:'09:30'});state.topicSig='';await loadData();$wb('#newsCfgFold').open=true;}catch(error){failW(error);}
  });
  $wb('#wbTopics')?.addEventListener('click',async event=>{
    const save=event.target.closest('[data-topic-save]'), refresh=event.target.closest('[data-topic-refresh]'), del=event.target.closest('[data-topic-delete]');if(!save&&!refresh&&!del)return;
    const card=event.target.closest('[data-topic-card]');if(!card)return;
    try{
       if(save){await postW('/api/news/topic/save',topicPayload(card));state.topicDirty.delete(card.dataset.topicCard);state.topicSig='';await loadData();}
      else if(refresh){refresh.disabled=true;refresh.textContent='抓取中…';const result=await postW('/api/news/topic/refresh',{id:refresh.dataset.topicRefresh});state.topicSig='';await loadData();toast(`主题抓取完成：${result.count||0} 条新文章。`,'success');}
       else{if(!confirm('删除这个主题订阅？已抓取的文章会保留。'))return;await postW('/api/news/topic/delete',{id:del.dataset.topicDelete});state.topicDirty.delete(card.dataset.topicCard);state.topicSig='';await loadData();}
    }catch(error){failW(error);}finally{if(refresh){refresh.disabled=false;refresh.textContent='现在抓取';}}
  });
  $wb('#wbShortlist')?.addEventListener('click',async event=>{
    const button=event.target.closest('[data-short-task]');if(!button)return;
    try{await postW('/api/news/to-task',{id:button.dataset.shortTask,date:''});button.textContent='已加入待办';button.disabled=true;await loadData();}catch(error){failW(error);}
  });

  $wb('#wbTokenPeriod')?.addEventListener('change',event=>{state.period=event.target.value;event.target.dataset.dirty='1';renderTokens(DATA||{});});
  $wb('#wbTokenSource')?.addEventListener('change',event=>{state.tokenSource=event.target.value||'all';renderTokens(DATA||{});});
  $wb('#wbMonthlyBudget')?.addEventListener('input',event=>{event.target.dataset.dirty='1';});
  $wb('#wbTokenSave')?.addEventListener('click',async()=>{
    const period=$wb('#wbTokenPeriod'),budget=$wb('#wbMonthlyBudget');
    try{await postW('/api/workbench/settings/save',{tokenPeriod:period.value,monthlyBudget:budget.value||0});delete period.dataset.dirty;delete budget.dataset.dirty;await loadData();}catch(error){failW(error);}
  });
  $wb('#wbRateList')?.addEventListener('input',()=>{state.rateDirty=true;});
  $wb('#wbRateSave')?.addEventListener('click',async()=>{
    const rates={...(readPrefs(DATA).modelRates||{})};
    let invalid=false;
    $$wb('.wb-rate-row',$wb('#wbRateList')).forEach(row=>{const fields=$$wb('[data-rate-field]',row),filled=fields.filter(input=>input.value.trim()!==''),key=row.dataset.rateKey;if(filled.length&&filled.length!==fields.length){invalid=true;return;}if(filled.some(input=>!input.checkValidity()||!Number.isFinite(Number(input.value))||Number(input.value)<0)){invalid=true;return;}if(filled.length===fields.length)rates[key]=Object.fromEntries(fields.map(input=>[input.dataset.rateField,Number(input.value)]));else delete rates[key];});
    if(invalid){toast('每个模型要么留空，要么完整填写输入、输出、缓存读、缓存写四项非负单价。','error');return;}
    try{await postW('/api/workbench/settings/save',{modelRates:rates});state.rateDirty=false;await loadData();}catch(error){failW(error);}
  });

  function resetTokenRecordForm(){
    const id=$wb('#tkRecordId'), save=$wb('#saveTokenBtn'), cancel=$wb('#cancelTokenEdit'), hint=$wb('#tokenHint');
    if(id)id.value='';
    if(save)save.textContent='保存记录';
    if(cancel)cancel.hidden=true;
    if(hint)hint.textContent='输入和输出必须是非负整数；保存后按来源和模型汇总。OpenCode、Command Code 由只读 reader 提供，不能在此重复手填。';
  }
  function editTokenRecord(record){
    if(!record)return;
    const source=$wb('#tkPlatform'), id=$wb('#tkRecordId'), dateInput=$wb('#tkDate'), provider=$wb('#tkProvider'), model=$wb('#tkModel'), tin=$wb('#tkIn'), tout=$wb('#tkOut'), cacheRead=$wb('#tkCacheR'), cacheWrite=$wb('#tkCacheW'), cost=$wb('#tkCost'), externalId=$wb('#tkExternalId'), note=$wb('#tkNote'), save=$wb('#saveTokenBtn'), cancel=$wb('#cancelTokenEdit'), hint=$wb('#tokenHint');
    if(source)source.value=['claude','codex','other'].includes(record.sourceId)?record.sourceId:'other';
    if(id)id.value=record.id||'';
    if(dateInput)dateInput.value=record.date||'';
    if(provider)provider.value=record.provider||'';
    if(model)model.value=record.model||'';
    if(tin)tin.value=record.tokenIn??'';
    if(tout)tout.value=record.tokenOut??'';
    if(cacheRead)cacheRead.value=record.cacheR??'';
    if(cacheWrite)cacheWrite.value=record.cacheW??'';
    if(cost)cost.value=record.cost??'';
    if(externalId)externalId.value=record.externalId||'';
    if(note)note.value=record.note||'';
    if(save)save.textContent='保存修改';
    if(cancel)cancel.hidden=false;
    if(hint)hint.textContent='正在编辑记录；保存会更新同一 id，不会新增重复行。';
    const fold=$wb('#tokenFold');if(fold?.classList.contains('closed'))$wb('#tokenFoldBtn')?.click();
    $wb('#tkModel')?.focus();
  }
  $wb('#ledgerBody')?.addEventListener('click',async event=>{
    const edit=event.target.closest('[data-token-edit]'), del=event.target.closest('[data-ledger-del]');
    if(edit){const record=(DATA?.tokenRecords||DATA?.ledger||[]).find(row=>row.id===edit.dataset.tokenEdit);editTokenRecord(record);return;}
    if(!del)return;
    if(!confirm('确定删除这条 Token 手动 / 导入记录？'))return;
    try{await postW('/api/token/records/delete',{id:del.dataset.ledgerDel});await loadData();toast('Token 记录已删除','success');}
    catch(error){failW(error);}
  });
  $wb('#cancelTokenEdit')?.addEventListener('click',()=>resetTokenRecordForm());
  $wb('#tokenImportBtn')?.addEventListener('click',async()=>{
    const text=$wb('#tokenImportText'),hint=$wb('#tokenImportHint');
    if(!text?.value.trim()){if(hint)hint.textContent='先粘贴 JSON 数组或 records 对象。';return;}
    try{
      const parsed=JSON.parse(text.value), records=Array.isArray(parsed)?parsed:parsed?.records;
      if(!Array.isArray(records))throw new Error('JSON 顶层须是数组或包含 records 数组。');
      const result=await postW('/api/token/records/import',{records});
      if(hint)hint.textContent=`已导入 ${result.added||0} 条，更新 ${result.updated||0} 条。`;
      text.value='';await loadData();
    }catch(error){if(hint)hint.textContent='导入失败：'+error.message;}
  });

  $wb('#wbDarkMode')?.addEventListener('change',async event=>{document.body.classList.add('theme-shift');setTimeout(()=>document.body.classList.remove('theme-shift'),260);document.body.dataset.theme=event.target.checked?'dark':'light';try{await postW('/api/workbench/settings/save',{darkMode:event.target.checked});await loadData();}catch(error){failW(error);}});
  $wb('#wbNotifications')?.addEventListener('change',async event=>{try{if(event.target.checked){if(!('Notification'in window)){event.target.checked=false;throw new Error('当前浏览器不支持通知。');}let permission=Notification.permission;if(permission==='default')permission=await Notification.requestPermission();if(permission!=='granted'){event.target.checked=false;throw new Error('浏览器未允许通知；设置没有开启。');}}await postW('/api/workbench/settings/save',{notifications:event.target.checked});await loadData();}catch(error){failW(error);}});
  $wb('#wbNotifyToggle')?.addEventListener('click',async()=>{
    if(!('Notification'in window)){toast('当前浏览器不支持通知。','error');return;}
    let permission=Notification.permission;if(permission==='default')permission=await Notification.requestPermission();
    if(permission!=='granted'){toast('浏览器未允许通知；可在浏览器站点设置里更改。','error');return;}
    try{await postW('/api/workbench/settings/save',{notifications:true});new Notification('工作台提醒已开启',{body:'页面保持打开时，会提醒临近的日程。'});await loadData();}catch(error){failW(error);}
  });
  $wb('#wbQuickLinks')?.addEventListener('input',event=>{event.target.dataset.dirty='1';});
  $wb('#wbQuickLinksSave')?.addEventListener('click',async()=>{
    const links=parseLinks($wb('#wbQuickLinks').value).map(item=>({name:item.label,url:item.url}));
    try{await postW('/api/workbench/settings/save',{quickLinks:links});delete $wb('#wbQuickLinks').dataset.dirty;await loadData();toast('快捷链接已保存','success');}catch(error){failW(error);}
  });
  $wb('#wbSummaryCopy')?.addEventListener('click',async()=>{if(!state.summaryLoaded)await loadSummary();try{await navigator.clipboard.writeText(state.summaryText);$wb('#wbSummaryCopy').textContent='已复制';toast('简报已复制','success');setTimeout(()=>{$wb('#wbSummaryCopy').textContent='复制简报';},1500);}catch(error){toast('复制失败：'+error.message,'error');}});
  $wb('#wbIcsFile')?.addEventListener('change',async event=>{
    const file=event.target.files?.[0];if(!file)return;const hint=$wb('#wbIcsHint');hint.textContent='正在导入…';
    try{const text=await file.text();const result=await postW('/api/schedule/import-ics',{ics:text});hint.textContent=`成功导入 ${result.count} 条日程。`;await loadData();}
    catch(error){hint.textContent=error.message;}finally{event.target.value='';}
  });
  $wb('#wbBackupCreate')?.addEventListener('click',async()=>{try{const result=await postW('/api/backup/create');$wb('#wbHealth').textContent=`已备份：${result.backup.name}`;state.backupLoaded=false;await loadBackups();toast(`已备份：${result.backup.name}`,'success');}catch(error){$wb('#wbHealth').textContent=error.message;failW(error);}});
  async function loadBackups(){
    const host=$wb('#wbBackups');if(!host)return;
    try{const result=await (await fetch('/api/backup/list',{cache:'no-store'})).json();const rows=result.backups||[];host.innerHTML=rows.length?rows.map(item=>`<div class="wb-task-row"><span>${escW(item.name)} <small class="hint">${Math.ceil(item.size/1024)} KB · ${escW(item.time)}</small></span><button type="button" class="btn" data-backup-restore="${escW(item.name)}">恢复</button></div>`).join(''):'<p class="hint">还没有工作台备份。</p>';state.backupLoaded=true;}
    catch(error){host.innerHTML=`<p class="hint">备份列表读取失败：${escW(error.message)}</p>`;}
  }
  $wb('#wbBackups')?.addEventListener('click',async event=>{const button=event.target.closest('[data-backup-restore]');if(!button)return;if(!confirm(`从「${button.dataset.backupRestore}」恢复数据？当前文件会被备份内容覆盖。`))return;try{const result=await postW('/api/backup/restore',{name:button.dataset.backupRestore});toast(`已恢复 ${result.restored} 个文件。`,'success');await loadData();}catch(error){failW(error);}});
  $wb('#wbHealthRetry')?.addEventListener('click',async()=>{await loadData();const hint=$wb('#wbHealth');if(hint){hint.textContent=dataError?'连接失败：'+dataError:'连接正常 · '+new Date(lastDataOkAt).toLocaleTimeString();hint.classList.toggle('wb-health-error',!!dataError);}});

  const baseTitle=document.title||'工作台';
  let timerEnd=0, timerRemaining=25*60, timerRunning=false, timerLogged=false, timerKind='focus', timerMinutes=25;
  try{const saved=JSON.parse(localStorage.getItem('wb-focus')||'null');if(saved){timerRemaining=Math.max(0,Number(saved.remaining)||0);timerEnd=Number(saved.end)||0;timerRunning=!!saved.running;timerLogged=!!saved.logged;timerKind=saved.kind==='break'?'break':'focus';timerMinutes=Math.max(1,Math.min(300,Number(saved.minutes)||25));}}catch(e){}
  function saveTimer(){try{localStorage.setItem('wb-focus',JSON.stringify({remaining:timerRemaining,end:timerEnd,running:timerRunning,logged:timerLogged,kind:timerKind,minutes:timerMinutes}));}catch(e){}}
  const timerClockW = seconds => String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
  function syncTimerTitle(){document.title=timerRunning&&timerRemaining>0?timerClockW(timerRemaining)+' · '+baseTitle:baseTitle;}
  function startFocusW(minutes,kind){
    timerMinutes=Math.max(1,Math.min(300,Number(minutes)||25));timerKind=kind==='break'?'break':'focus';
    timerRemaining=timerMinutes*60;timerEnd=Date.now()+timerRemaining*1000;timerRunning=true;timerLogged=false;paintTimer();
  }
  $wb('#wbFocusStart')?.closest('.toolbar')?.insertAdjacentHTML('beforeend','<button type="button" class="btn" id="wbFocusBreak" title="5 分钟短休，复用现有计时与记录逻辑">5 分钟短休</button>');
  function paintTimer(){
    if(timerRunning)timerRemaining=Math.max(0,Math.ceil((timerEnd-Date.now())/1000));
    const clock=$wb('#wbFocusClock');if(clock)clock.textContent=timerClockW(timerRemaining);
    const hint=$wb('#wbFocusHint');if(hint)hint.textContent=timerRunning?(timerKind==='break'?'短休计时进行中。':'计时进行中。'):timerRemaining===0?(timerKind==='break'?'短休结束，可以继续专注。':'本轮结束，已记录专注时间。'):'准备好后开始计时。';
    if(timerRunning&&timerRemaining===0){timerRunning=false;if(!timerLogged){timerLogged=true;const minutes=timerMinutes,kind=timerKind;postW('/api/workbench/focus',{minutes,kind}).then(()=>loadData()).catch(failW);if('Notification'in window&&Notification.permission==='granted'&&readPrefs(DATA).notifications)new Notification(kind==='break'?'短休结束':'专注时间结束',{body:`已完成 ${minutes} 分钟。`});}}
    syncTimerTitle();saveTimer();
  }
  $wb('#wbFocusStart')?.addEventListener('click',()=>startFocusW($wb('#wbFocusMinutes')?.value,'focus'));
  $wb('#wbFocusBreak')?.addEventListener('click',()=>startFocusW(5,'break'));
  $wb('#wbFocusPause')?.addEventListener('click',()=>{if(timerRunning){timerRemaining=Math.max(0,Math.ceil((timerEnd-Date.now())/1000));timerRunning=false;}else if(timerRemaining>0){timerEnd=Date.now()+timerRemaining*1000;timerRunning=true;}paintTimer();});
  $wb('#wbFocusReset')?.addEventListener('click',()=>{timerRunning=false;timerLogged=false;timerRemaining=(timerKind==='break'?5:(Number($wb('#wbFocusMinutes')?.value)||25))*60;timerEnd=0;paintTimer();});
  paintTimer();state.focusTimer=window.setInterval(paintTimer,500);

  let notifyLock=false;
  function checkNotifications(d){
    if(notifyLock||!readPrefs(d).notifications||!('Notification'in window)||Notification.permission!=='granted')return;
    notifyLock=true;
    try{
      const now=new Date(), today=d.today, events=[...(d.cal?.todayEvents||[]),...(d.cal?.soon||[])];
      for(const event of events){if(event.done)continue;const day=event.occurrenceDate||event.date;if(!day)continue;let at;
        if(event.start)at=new Date(`${day}T${event.start}:00`);else at=new Date(`${day}T09:00:00`);
        const delta=at-now,key=`${event.id}:${day}`;
        if(delta>=0&&delta<=5*60*1000&&!state.notified.has(key)){state.notified.add(key);const notice=new Notification('日程即将开始',{body:`${event.start?event.start+' · ':''}${event.title}`});notice.onclick=()=>{window.focus();showPage('sched');};}
      }
    }finally{notifyLock=false;}
  }

  $wb('#wbNaturalAdd')?.addEventListener('click',async()=>{
    const input=$wb('#wbNaturalText'),hint=$wb('#wbNaturalHint');if(!input.value.trim()){input.focus();return;}hint.textContent='识别中…';
    try{const result=await postW('/api/schedule/natural',{text:input.value.trim()});const item=result.item||{};const when=item.start?`${item.date} ${item.start}${item.end?`–${item.end}`:''}`:`${item.date} 全天`;hint.textContent=`已添加：${item.title}（${when}）`;input.value='';await loadData();}
    catch(error){hint.textContent=error.message;}
  });
  $wb('#wbNaturalText')?.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();$wb('#wbNaturalAdd').click();}});

  function syncBatchBar(){const undo=$wb('#wbNewsUndo');if(undo)undo.hidden=!state.lastUndo.length;}
  $wb('#newsBody')?.addEventListener('click',async event=>{
    const button=event.target.closest('[data-news-task]');if(!button)return;
    try{await postW('/api/news/to-task',{id:button.dataset.newsTask});button.textContent='已加入待办';button.disabled=true;}
    catch(error){failW(error);}
  });
  $wb('#wbNewsSelectAll')?.addEventListener('change',event=>{$$wb('[data-news-select]',$wb('#newsBody')).forEach(input=>input.checked=event.target.checked);});
  $wb('#wbNewsMarkRead')?.addEventListener('click',async()=>{
    const ids=$$wb('[data-news-select]:checked',$wb('#newsBody')).map(input=>input.dataset.newsSelect);if(!ids.length){toast('先选几篇文章。','info');return;}
    try{const result=await postW('/api/news/batch',{ids,status:'done'});state.lastUndo=result.undo||[];syncBatchBar();await loadData();}
    catch(error){failW(error);}
  });
  $wb('#wbNewsUndo')?.addEventListener('click',async()=>{try{await postW('/api/news/undo',{items:state.lastUndo});state.lastUndo=[];syncBatchBar();await loadData();}catch(error){failW(error);}});

  const dialog=$wb('#wbSearchDialog'), searchInput=$wb('#wbSearchInput'), results=$wb('#wbSearchResults');
  const searchCount=$wb('#wbSearchCount'), searchClear=$wb('#wbSearchClear');
  const SEARCH_TYPES={schedule:'日程',news:'资讯',project:'项目',capture:'收集'};
  let searchActive=-1, searchSeq=0;
  function setSearchActive(index){
    const buttons=results?[...results.querySelectorAll('[data-search-index]')]:[];
    if(!buttons.length){searchActive=-1;return;}
    searchActive=Math.max(0,Math.min(buttons.length-1,index));
    buttons.forEach((button,i)=>{button.classList.toggle('is-active',i===searchActive);button.setAttribute('aria-selected',i===searchActive?'true':'false');});
    buttons[searchActive].scrollIntoView({block:'nearest'});
  }
  function openSearch(){
    if(!dialog)return;
    if(!dialog.open)dialog.showModal();
    searchActive=-1;searchSeq++;
    if(searchClear)searchClear.hidden=!searchInput.value;
    runSearch(searchInput.value);
    searchInput.focus();searchInput.select();
  }
  $wb('#wbSearchOpen')?.addEventListener('click',openSearch);
  $wb('#wbSearchClose')?.addEventListener('click',()=>dialog.close());
  searchClear?.addEventListener('click',()=>{searchInput.value='';searchClear.hidden=true;searchSeq++;searchActive=-1;runSearch('');searchInput.focus();});
  dialog?.addEventListener('close',()=>{searchActive=-1;});
  // ---- 刷新数据：加载态 / 防并发 / 离线失败可重试 ----
  const refreshBtn=$wb('#refreshBtn');
  function finishRefreshButton(ok){
    if(!refreshBtn)return;
    refreshBtn.disabled=false;refreshBtn.setAttribute('aria-busy','false');refreshBtn.textContent=ok?'刷新数据':'重试刷新';
  }
  async function refreshWithFeedback(){
    if(state.refreshing||!refreshBtn)return;
    if(navigator.onLine===false){finishRefreshButton(false);toast('当前离线，无法刷新数据；联网后点「重试刷新」。','error',4500);return;}
    state.refreshing=true;refreshBtn.disabled=true;refreshBtn.setAttribute('aria-busy','true');refreshBtn.textContent='刷新中…';
    try{
      await loadData();
      if(document.body.classList.contains('locked')){toast('访问已失效，请重新输入访问密码。','error',4000);return;}
      const failed=typeof dataError!=='undefined'&&!!dataError;
      if(failed)throw new Error(dataError);
      finishRefreshButton(true);toast('数据已刷新','success',1800);
    }catch(error){
      finishRefreshButton(false);
      toast(navigator.onLine===false?'当前离线，无法刷新数据；联网后点「重试刷新」。':'刷新失败：'+(error?.message||'连接异常')+'；可点「重试刷新」。','error',4500);
    }finally{state.refreshing=false;}
  }
  async function checkHealthWithFeedback(){
    const hint=$wb('#wbHealth');
    if(hint){hint.textContent='检查中…';hint.classList.remove('wb-health-error');}
    if(state.refreshing)return;
    state.refreshing=true;
    try{
      await loadData();
      if(hint){hint.textContent=typeof dataError!=='undefined'&&dataError?'连接失败：'+dataError:'连接正常 · '+new Date(lastDataOkAt).toLocaleTimeString();hint.classList.toggle('wb-health-error',!!(typeof dataError!=='undefined'&&dataError));}
      if(document.body.classList.contains('locked'))toast('访问已失效，请重新输入访问密码。','error',4000);
      else if(typeof dataError!=='undefined'&&dataError)toast('连接失败：'+dataError,'error',4000);
      else toast('数据连接正常','success',1800);
    }finally{state.refreshing=false;}
  }
  document.addEventListener('click',event=>{
    if(event.target.closest('#refreshBtn')){event.preventDefault();event.stopPropagation();refreshWithFeedback();}
    else if(event.target.closest('#wbHealthRetry')){event.preventDefault();event.stopPropagation();checkHealthWithFeedback();}
  },true);
  window.addEventListener('offline',()=>toast('网络已断开，数据可能不是最新；恢复后可点「刷新数据」重试。','error',4000));
  window.addEventListener('online',()=>toast('网络已恢复，可点「刷新数据」同步。','info',2500));

  // ---- 快捷键与帮助浮层 ----
  const WB_PAGES=['overview','sched','news','projects','tools','token','books','vault'];
  const WB_PAGE_NAMES=['总览','日程','资讯','项目','工具','Token','书架','密钥库'];
  function buildHelp(){
    const existing=$wb('#wbShortcutHelp');if(existing)return existing;
    const help=document.createElement('div');
    help.id='wbShortcutHelp';help.className='wb-shortcut-dialog';help.setAttribute('role','dialog');help.setAttribute('aria-label','快捷键说明');help.hidden=true;
    help.innerHTML=`<div class="wb-shortcut-head"><b>快捷键</b><button type="button" class="btn" id="wbShortcutClose" aria-label="关闭快捷键说明">关闭</button></div><div class="wb-shortcut-list"><div><span>打开搜索</span><kbd>Ctrl / ⌘ + K</kbd></div><div><span>显示 / 隐藏本说明</span><kbd>?</kbd></div><div><span>切换左侧 8 个页面</span><kbd>Alt + 1 ~ 8</kbd></div><div><span>关闭本说明</span><kbd>Esc</kbd></div></div><p class="hint">${WB_PAGES.map((p,i)=>`Alt+${i+1} ${escW(WB_PAGE_NAMES[i])}`).join(' · ')}；在输入框、文本域、下拉框内输入时快捷键不会触发。</p>`;
    document.body.appendChild(help);
    $wb('#wbShortcutClose',help).addEventListener('click',()=>toggleHelp(false));
    return help;
  }
  function toggleHelp(force){
    const help=buildHelp(),next=typeof force==='boolean'?force:!state.helpOpen;
    if(next===state.helpOpen)return;
    state.helpOpen=next;help.hidden=!next;
    const btn=$wb('#wbShortcutHelpBtn');if(btn)btn.setAttribute('aria-expanded',next?'true':'false');
    if(next){state.helpReturnFocus=document.activeElement;$wb('#wbShortcutClose',help)?.focus();}
    else if(state.helpReturnFocus?.isConnected){state.helpReturnFocus.focus();state.helpReturnFocus=null;}
  }
  const helpBtn=document.createElement('button');
  helpBtn.type='button';helpBtn.id='wbShortcutHelpBtn';helpBtn.className='btn wb-help-btn';helpBtn.textContent='快捷键 ?';helpBtn.setAttribute('aria-controls','wbShortcutHelp');helpBtn.setAttribute('aria-expanded','false');
  $wb('#refreshBtn')?.parentElement?.appendChild(helpBtn);
  helpBtn.addEventListener('click',()=>toggleHelp());
  buildHelp();
  const isTypingW = target => !!(target?.closest?.('input,textarea,select,[contenteditable="true"],[contenteditable=""]')||target?.isContentEditable);
  document.addEventListener('keydown',event=>{
    if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){event.preventDefault();openSearch();return;}
    if(event.defaultPrevented||event.isComposing||isTypingW(event.target))return;
    if(event.key==='Escape'&&state.helpOpen){event.preventDefault();toggleHelp(false);return;}
    if(event.key==='?'&&!event.ctrlKey&&!event.metaKey&&!event.altKey){event.preventDefault();toggleHelp();return;}
    if(event.altKey&&!event.ctrlKey&&!event.metaKey&&/^[1-8]$/.test(event.key)){
      event.preventDefault();
      if(typeof showPage==='function')showPage(WB_PAGES[Number(event.key)-1]);
      return;
    }
  });
  const searchTerms = query => query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  function markText(text, terms){
    const raw=String(text||''), patterns=terms.filter(Boolean).map(t=>t.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'));
    if(!patterns.length)return escW(raw);
    return raw.split(new RegExp('('+patterns.join('|')+')','gi'))
      .map((part,index)=>index%2?'<mark>'+escW(part)+'</mark>':escW(part)).join('');
  }
  function renderSearchRows(rows, terms){
    if(!rows.length){results.innerHTML='<p class="empty">没有找到匹配内容，换个关键词试试。</p>';return;}
    results.innerHTML=rows.map((row,index)=>{
      const label=SEARCH_TYPES[row.type]||row.type;
      const detail=row.note?markText(row.note,terms):label;
      return `<button class="wb-search-row" type="button" role="option" data-search-index="${index}" data-type="${escW(row.type)}"><span class="wb-search-badge">${escW(label)}</span><span class="wb-search-body"><b>${markText(row.title,terms)}</b><small>${detail}</small></span>${row.date?`<span class="wb-search-date">${escW(row.date)}</span>`:''}</button>`;
    }).join('');
    results._rows=rows;setSearchActive(0);
  }
  async function runSearch(query){
    const seq=++searchSeq, text=query.trim(), terms=searchTerms(text);
    if(searchCount)searchCount.hidden=true;
    if(searchClear)searchClear.hidden=!query;
    if(!text){results.innerHTML='<p class="hint">输入关键词搜索日程、资讯、项目和快速收集。</p>';results._rows=[];searchActive=-1;return;}
    results.innerHTML='<p class="hint">搜索中…</p>';
    try{
      const response=await fetch('/api/workbench/search?q='+encodeURIComponent(text),{cache:'no-store'});
      if(!response.ok)throw new Error('HTTP '+response.status);
      const result=await response.json();
      if(seq!==searchSeq)return;
      const rows=result.results||[];
      if(searchCount){searchCount.textContent=rows.length+' 条';searchCount.hidden=false;}
      renderSearchRows(rows,terms);
    }
    catch(error){if(seq===searchSeq)results.innerHTML=`<p class="hint">搜索失败：${escW(error.message)}</p>`;}
  }
  searchInput?.addEventListener('input',()=>{clearTimeout(state.searchTimer);state.searchTimer=setTimeout(()=>runSearch(searchInput.value),160);});
  searchInput?.addEventListener('keydown',event=>{
    const buttons=results?[...results.querySelectorAll('[data-search-index]')]:[];
    if(event.key==='ArrowDown'){event.preventDefault();if(buttons.length)setSearchActive(searchActive+1);}
    else if(event.key==='ArrowUp'){event.preventDefault();if(buttons.length)setSearchActive(searchActive-1);}
    else if(event.key==='Enter'&&buttons.length&&searchActive>=0){event.preventDefault();buttons[searchActive].click();}
  });
  function openSearchRow(row){
    if(!row)return;dialog.close();
    if(row.type==='schedule'){showPage('sched');const eventRow=(DATA?.cal?.all||[]).find(item=>item.id===row.id);if(eventRow?.date){schedSelDate=eventRow.date;schedMonth=eventRow.date.slice(0,7);}schedSelEv=row.id;renderSchedule(DATA.cal,DATA.today);}
    else if(row.type==='news'){showPage('news');const item=(DATA?.allNews||[]).find(news=>news.id===row.id);if(item)setNewsDate(item.date||'');$wb('#newsSearch').value=row.title;$wb('#newsSearch').dispatchEvent(new Event('input',{bubbles:true}));}
    else if(row.type==='project'){showPage('projects');$wb(`[data-project-card="${CSS.escape(row.id)}"]`)?.scrollIntoView({block:'center'});}
    else{showPage('tools');$wb('#wbCaptures')?.scrollIntoView({block:'center'});}
  }
  results?.addEventListener('click',event=>{
    const button=event.target.closest('[data-search-index]');
    if(button)openSearchRow(results._rows?.[Number(button.dataset.searchIndex)]);
  });
  results?.addEventListener('mousemove',event=>{
    const button=event.target.closest('[data-search-index]');
    if(button){const i=Number(button.dataset.searchIndex);if(i!==searchActive)setSearchActive(i);}
  });

  $wb('#wbToolsTitle')?.closest('.pageview')?.addEventListener('transitionend',()=>{});
  document.querySelectorAll('[data-page="tools"]').forEach(button=>button.addEventListener('click',()=>{if(!state.backupLoaded)loadBackups();if(!state.summaryLoaded)loadSummary();}));
  document.querySelectorAll('[data-page="projects"]').forEach(button=>button.addEventListener('click',()=>{}));
  if(DATA)renderWorkbench(DATA);
})();
