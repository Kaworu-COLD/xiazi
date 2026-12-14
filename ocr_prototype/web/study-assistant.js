'use strict';

function initStudyAssistant() {
  const panel=document.querySelector('#studyAssistant');
  if(!panel)return;
  const get=id=>panel.querySelector('#'+id);
  const form=get('studyAIForm'),input=get('studyAIQuestion'),send=get('sendStudyAI');
  const stop=get('stopStudyAI'),clear=get('clearStudyAI'),status=get('studyAIStatus');
  const conversation=get('studyAIConversation'),config=get('studyAIConfig'),retry=get('retryStudyAIConfig');
  const context=get('studyAIContext'),current=get('askCurrentArticle');
  let configured=false,busy=false,mode='qa',request=null,sequence=0,article=null,previous=[];
  const element=upgradeElement;

  function currentArticleInfo() {
    const active=document.querySelector('#readingIndex a[aria-current="page"]');
    if(!active||document.querySelector('#knowledgePanel')?.hidden||document.querySelector('#readingArticle')?.hidden)return null;
    const id=new URLSearchParams(active.hash.slice(1)).get('article');
    const title=document.querySelector('#readingTitle')?.textContent;
    return id&&title?{id,title}:null;
  }
  function sync() {
    const blocked=Boolean(assistantJob&&assistantJob!==panel);
    send.disabled=!configured||busy||blocked||input.value.trim().length<2;
    send.textContent=busy?'正在查证…':mode==='story'?'讲给我听':'发送';
    stop.hidden=!busy;clear.disabled=!busy&&!conversation.children.length&&!input.value&&!article;
    current.disabled=busy||!currentArticleInfo();input.disabled=busy;
    for(const button of panel.querySelectorAll('[data-study-mode],[data-study-question]'))button.disabled=busy;
    get('clearStudyAIContext').disabled=busy;
  }
  function setMode(value) {
    mode=value;
    for(const button of panel.querySelectorAll('[data-study-mode]'))button.setAttribute('aria-pressed',String(button.dataset.studyMode===mode));
    sync();
  }
  function setArticle(value) {
    article=value;context.hidden=!value;
    context.querySelector('span').textContent=value?'围绕：'+value.title:'';
    sync();
  }
  function stopWaiting() {
    sequence++;request?.abort();request=null;busy=false;
    panel.removeAttribute('aria-busy');releaseAssistant(panel);sync();
  }
  function safeLink(text,url) {
    const link=element('a',text);
    try {
      const parsed=new URL(url,location.origin);
      if(parsed.protocol==='https:'||(parsed.origin===location.origin&&parsed.pathname==='/study')) {
        link.href=parsed.href;
        if(parsed.origin!==location.origin){link.target='_blank';link.rel='noopener noreferrer';}
      }
    }catch(_error){/* Keep an unlinked source title when a source URL is malformed. */}
    return link;
  }
  function renderReply(turn,result,number) {
    const paragraphs=Array.isArray(result.paragraphs)?result.paragraphs:[];
    if(result.status==='assisted'&&paragraphs.length) {
      if(result.story_notice)turn.append(element('p',result.story_notice,'study-ai-story-note'));
      for(const row of paragraphs) {
        const paragraph=element('p',row.text,'study-ai-paragraph');
        for(const id of row.evidence_ids||[]) {
          const reference=element('button','['+id+']','study-ai-ref');reference.type='button';
          reference.setAttribute('aria-label','查看资料 '+id);
          reference.addEventListener('click',()=>{
            const details=turn.querySelector('.study-ai-sources');details.open=true;
            const target=document.getElementById('study-ai-'+number+'-'+id);
            if(target){target.focus({preventScroll:true});target.scrollIntoView({block:'nearest'});}
          });
          paragraph.append(document.createTextNode(' '),reference);
        }
        turn.append(paragraph);
      }
    } else turn.append(element('p',result.answer||'本次未获得可核对的回答，请重试。','study-ai-paragraph'));
    const excerpts=Array.isArray(result.excerpts)?result.excerpts:[];
    if(excerpts.length) {
      const sources=element('details','','study-ai-sources');
      sources.append(element('summary',(result.status==='assisted'?'查看依据与出处':'查看相关资料')+'（'+excerpts.length+'条）'));
      sources.append(element('p','以下为研学整理摘录，非史料原文；来源链接供进一步查阅，本次未实时读取链接全文。','muted'));
      for(const row of excerpts) {
        const section=element('section','','study-ai-source');section.id='study-ai-'+number+'-'+row.id;section.tabIndex=-1;
        const cited=(result.evidence_ids||[]).includes(row.id);
        section.append(safeLink('['+row.id+'] '+row.title+' · '+row.heading+(cited?'':'（相关材料）'),row.article_url),
          element('blockquote',row.text));
        for(const source of row.citations||[]) {
          section.append(safeLink(source.publisher+' · '+source.title,source.url));
          if(source.note)section.append(element('p',source.note,'muted'));
        }
        sources.append(section);
      }
      turn.append(sources);
    }
    turn.append(element('p',(result.external_network_used?'DeepSeek · '+(result.model||'云端辅助'):'本地资料检索')+
      ' · AI辅助内容，仍需核对史料。','study-ai-footnote'));
  }
  async function checkConfig() {
    retry.hidden=true;config.textContent='正在检查云端连接配置…';
    const result=await getAssistantStatus();
    configured=result.configured;
    config.textContent=configured?'DeepSeek 已配置 · 先查资料，再回答':result.message||'请先配置云端 DeepSeek。';
    config.title=result.model||'';retry.hidden=configured;sync();
  }
  retry.addEventListener('click',()=>{assistantStatusRequest=null;checkConfig();});
  for(const button of panel.querySelectorAll('[data-study-mode]'))button.addEventListener('click',()=>setMode(button.dataset.studyMode));
  for(const button of panel.querySelectorAll('[data-study-question]'))button.addEventListener('click',()=>{
    input.value=button.dataset.studyQuestion;setArticle(null);setMode(button.hasAttribute('data-study-story')?'story':'qa');input.focus();
  });
  current.addEventListener('click',()=>{
    const info=currentArticleInfo();if(!info)return;
    setArticle(info);input.value='请根据这篇文章'+(mode==='story'?'讲一个有史料依据的小故事。':'介绍主要史实，并指出需要注意的地方。');input.focus();sync();
  });
  get('clearStudyAIContext').addEventListener('click',()=>setArticle(null));
  input.addEventListener('input',sync);
  input.addEventListener('keydown',event=>{
    if(event.key==='Enter'&&(event.ctrlKey||event.metaKey)&&!event.isComposing){event.preventDefault();form.requestSubmit();}
  });
  stop.addEventListener('click',()=>{stopWaiting();status.textContent='已停止等待。云端已提交的请求可能仍会执行并计费。';});
  clear.addEventListener('click',()=>{
    const wasBusy=busy;stopWaiting();previous=[];conversation.replaceChildren();conversation.hidden=true;
    input.value='';setArticle(null);status.textContent=wasBusy?'已清空对话。已提交的云端请求可能仍会执行并计费。':'';input.focus();sync();
  });
  let turnNumber=0;
  form.addEventListener('submit',async event=>{
    event.preventDefault();const question=input.value.trim();
    if(send.disabled||question.length<2||question.length>300||!claimAssistant(panel))return;
    const version=++sequence;request=new AbortController();busy=true;panel.setAttribute('aria-busy','true');sync();
    status.textContent=mode==='story'?'正在查找资料，编写史实小故事…':'正在检索相关史料依据…';
    try {
      const result=await upgradeRequest('/assistant/study',{question,mode,previous_questions:previous.slice(-3),
        ...(article?{article_id:article.id}:{}),consent_cloud_text:true},{signal:request.signal,timeout:55000});
      if(version!==sequence)return;
      if(!result||typeof result.status!=='string')throw new Error('服务返回的回答无法读取，请重试。');
      const turn=element('article','','study-ai-turn');
      turn.append(element('h3',question));renderReply(turn,result,++turnNumber);conversation.append(turn);conversation.hidden=false;
      // Bound both the visible conversation and what is transmitted next time.
      while(conversation.children.length>4)conversation.firstElementChild.remove();
      if(result.status==='assisted'){previous.push(question);previous=previous.slice(-3);input.value='';}
      status.textContent=result.status==='assisted'?'回答已生成，可继续追问。':
        result.status==='insufficient_evidence'?'资料不足，没有补写未经证实的史实。':'回答未通过依据检查，请查看资料或重试。';
      turn.scrollIntoView({block:'nearest'});
    }catch(error){if(version===sequence&&error.name!=='AbortError')status.textContent=error.message;}
    finally {if(version===sequence){busy=false;panel.removeAttribute('aria-busy');releaseAssistant(panel);sync();}}
  });
  const title=document.querySelector('#readingTitle'),knowledge=document.querySelector('#knowledgePanel');
  if(title)new MutationObserver(sync).observe(title,{childList:true,subtree:true});
  if(knowledge)new MutationObserver(sync).observe(knowledge,{attributes:true,attributeFilter:['hidden']});
  document.addEventListener('assistantactivity',sync);
  window.addEventListener('pagehide',()=>{
    if(busy){stopWaiting();status.textContent='已停止等待。已提交的云端请求可能仍会执行并计费。';}
  });
  sync();checkConfig();
}

document.addEventListener('DOMContentLoaded',initStudyAssistant);
