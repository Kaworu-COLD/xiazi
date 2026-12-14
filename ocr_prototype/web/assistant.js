'use strict';

let assistantStatusRequest;
let assistantJob=null;
let assistantPageHidden=false;
window.addEventListener('pagehide',()=>{assistantPageHidden=true;});
window.addEventListener('pageshow',()=>{assistantPageHidden=false;document.dispatchEvent(new Event('assistantactivity'));});
function claimAssistant(owner) {if(assistantPageHidden||assistantJob)return false;assistantJob=owner;document.dispatchEvent(new Event('assistantactivity'));return true;}
function releaseAssistant(owner) {if(assistantJob===owner){assistantJob=null;document.dispatchEvent(new Event('assistantactivity'));}}
function getAssistantStatus() {
  if(!assistantStatusRequest)assistantStatusRequest=upgradeRequest('/assistant/status',null,{timeout:10000})
    .then(status=>{if(typeof status?.configured!=='boolean')throw new Error();return status;})
    .catch(()=>({configured:false,message:'云端配置状态暂时无法读取，请刷新页面重试。'}));
  return assistantStatusRequest;
}

function appendAssistantAnswer(container,response) {
  const answer=upgradeElement('div',response.answer||response.message||'未收到回答。','assistant-answer');
  container.append(answer);
  if(response.external_network_used)container.append(upgradeElement('p',
    '云端模型：'+response.model+' · AI辅助内容，未经专家审校，请对照出处核实。','upgrade-note'));
}

function appendAssistantEvidence(container,rows,{collapsible=true}={}) {
  if(!rows?.length)return;
  const details=upgradeElement(collapsible?'details':'div','','assistant-sources');
  if(collapsible)details.append(upgradeElement('summary','查看字词依据（'+rows.length+'条）'));
  for(const row of rows) {
    const article=upgradeElement('article','','qa-excerpt');
    const link=upgradeElement('a','['+row.id+'] '+row.character+' '+row.unicode);
    link.href='/?q='+encodeURIComponent(row.unicode);link.target='_blank';link.rel='noopener';
    article.append(link,upgradeElement('p',(row.definitions||[]).map(item=>item.text).join('；')));
    if(row.pronunciations?.length)article.append(upgradeElement('p','拟音：'+row.pronunciations.join('；'),'upgrade-note'));
    for(const source of row.source_records||[])article.append(upgradeElement('p',sourceDescription(source),'upgrade-note'));
    for(const note of row.quality_notes_zh||[])article.append(upgradeElement('p',note,'upgrade-note'));
    details.append(article);
  }
  container.append(details);
}

function initCandidateAssistant() {
  const panel=upgradeElement('details','','upgrade-section');panel.id='candidateAssistant';
  panel.innerHTML='<summary>AI候选复核</summary><p id="assistantConfigStatus" class="upgrade-note">正在检查云端配置…</p><p id="assistantTarget" class="upgrade-note"></p><label>已知上下文（可选）<input id="assistantContext" maxlength="300" placeholder="例如：这段已知与动物有关"></label><p class="upgrade-note">点击后将候选释义及所填上下文发送到华为云，按接口用量计费。AI仅辅助对照词典，字形仍需人工核实。</p><button id="reviewWithAI" type="button" disabled>AI复核当前字</button><p id="assistantReviewStatus" role="status" aria-live="polite"></p><div id="assistantReviewResult"></div>';
  document.querySelector('#candidates').after(panel);
  const button=panel.querySelector('#reviewWithAI'),context=panel.querySelector('#assistantContext');
  const message=panel.querySelector('#assistantReviewStatus'),result=panel.querySelector('#assistantReviewResult');
  let configured=false,current=null,currentObservation=null,blocked=false,sequence=0,request=null,busy=false;
  function sync() {
    const item=state.page?.characters[state.activeIndex];
    const unavailable=Boolean(item?.rejected||item?.inference_pending||state.busy);
    if(current!==item||currentObservation!==item?.observation||blocked!==unavailable) {
      current=item;currentObservation=item?.observation;blocked=unavailable;
      sequence++;request?.abort();busy=false;releaseAssistant(panel);
      context.value='';message.textContent='';result.replaceChildren();panel.removeAttribute('aria-busy');
    }
    panel.querySelector('#assistantTarget').textContent=item?'当前：第 '+(item.index+1)+' 字':'识别图片后，选择要复核的字框。';
    button.disabled=assistantPageHidden||!configured||state.busy||busy||Boolean(assistantJob&&assistantJob!==panel)||!item?.observation||item.rejected||item.inference_pending;
    button.textContent=busy?'正在复核…':'AI复核当前字';
    context.disabled=busy||state.busy||!item;
    if(item?.rejected)message.textContent='这组候选已标记为不正确，请先调整字框或重新识别。';
  }
  context.addEventListener('input',()=>{message.textContent='';result.replaceChildren();});
  getAssistantStatus().then(status=>{
    configured=status.configured;
    panel.querySelector('#assistantConfigStatus').textContent=configured?'云端已配置 · '+status.model:status.message;
    sync();
  });
  button.addEventListener('click',async()=>{
    if(button.disabled||!claimAssistant(panel))return;
    const item=current,version=++sequence;
    request=new AbortController();busy=true;sync();panel.setAttribute('aria-busy','true');
    result.replaceChildren();message.textContent='正在依据字典比较候选…';
    try {
      const response=await upgradeRequest('/assistant/review',{
        observation:item.observation,context:context.value.trim(),consent_cloud_text:true,
      },{signal:request.signal,timeout:45000});
      if(version!==sequence||item!==current)return;
      message.textContent=response.status==='assisted'?'已返回辅助意见，请核对原图和出处。':response.answer;
      appendAssistantAnswer(result,response);
      if(response.suggested_unicode)result.append(upgradeElement('p','DS暂定候选：'+response.suggested_unicode+'（待核实）'));
      document.dispatchEvent(new CustomEvent('candidateassisted',{detail:{item,observation:item.observation,response}}));
      for(const row of response.evidence||[]) {
        const article=upgradeElement('article','','qa-excerpt');
        const link=upgradeElement('a','['+row.id+'] 候选 '+row.rank+' · '+row.character+' '+row.unicode);
        link.href='/?q='+encodeURIComponent(row.unicode);
        article.append(link,upgradeElement('p',row.definitions.map(definition=>definition.text).join('；')));
        for(const source of row.source_records)article.append(upgradeElement('p',sourceDescription(source),'upgrade-note'));
        result.append(article);
      }
    } catch(error) {if(version===sequence&&error.name!=='AbortError')message.textContent=error.message;}
    finally {if(version===sequence){busy=false;panel.removeAttribute('aria-busy');releaseAssistant(panel);sync();}}
  });
  window.addEventListener('pagehide',()=>{
    if(busy){sequence++;request?.abort();busy=false;panel.removeAttribute('aria-busy');releaseAssistant(panel);
      message.textContent='已停止等待，返回后可重新复核。';sync();}
  });
  document.addEventListener('recognitionstatechange',sync);document.addEventListener('assistantactivity',sync);sync();
}

function initPageAssistant() {
  const panel=upgradeElement('div','','upgrade-section assistant-page');panel.id='pageAssistant';
  panel.innerHTML='<div class="reading-actions"><button id="reviewPageWithAI" type="button" disabled>AI联读</button><button id="stopPageAI" type="button" hidden>停止</button></div><details class="assistant-options"><summary>联读设置</summary><p id="pageAIConfigStatus" class="upgrade-note">正在检查云端配置…</p><label>已知背景（可选）<input id="pageAIContext" maxlength="300" placeholder="文献主题或已经核实的文字"></label><label class="check-label"><input id="pageAIImages" type="checkbox" checked>图片辅助：发送原图缩略图、目标字框和候选字形给云端DS</label><p class="upgrade-note">按每批最多6字比较字形与词典；AI候选仍待核实，按云端用量计费。关闭图片辅助则仅发送文字。停止后，已提交的请求可能继续计费。</p></details><p id="pageAIStatus" role="status" aria-live="polite"></p>';
  document.querySelector('#numberedReading').before(panel);
  const button=panel.querySelector('#reviewPageWithAI'),stop=panel.querySelector('#stopPageAI');
  document.querySelector('.page-results-head').append(panel.querySelector('.reading-actions'));
  const context=panel.querySelector('#pageAIContext'),auto=document.querySelector('#autoPageAI');
  const autoHint=document.querySelector('#autoPageAIHint');
  const useImages=panel.querySelector('#pageAIImages');
  const message=panel.querySelector('#pageAIStatus');
  let configured=false,identity='',sequence=0,request=null,busy=false,completed=false,pageSource=null,queued=false;
  const attempted=new Set(),reviews=new Map(),renderedReviews=new WeakMap();
  const usable=item=>Boolean(item.observation&&!item.rejected&&!item.inference_pending&&item.candidates?.length);
  function pageIdentity() {return state.page?state.page.direction+'|'+state.page.characters.map(item=>
    [item.index,item.observation?.signature,Boolean(item.rejected),Boolean(item.inference_pending)].join(':')).join(';'):'';}
  function cancel(clear=true) {
    sequence++;request?.abort();busy=false;releaseAssistant(panel);panel.removeAttribute('aria-busy');
    if(clear){completed=false;reviews.clear();renderRows();message.textContent='';}
  }
  function sync() {
    const pageChanged=pageSource!==state.page;
    if(pageChanged){pageSource=state.page;attempted.clear();}
    const next=pageIdentity();
    if(pageChanged||next!==identity||state.busy&&busy){identity=next;cancel();}
    const available=Boolean(state.page?.characters.some(usable));
    button.disabled=assistantPageHidden||!configured||state.busy||busy||Boolean(assistantJob)||!available;
    button.textContent=busy?'联读中…':completed?'重新联读':'AI联读';
    context.disabled=busy;useImages.disabled=busy||!configured;auto.disabled=!configured;stop.hidden=!busy;
    if(configured)autoHint.textContent=(useImages.checked?'云端DS看图辅助':'云端DS仅文字辅助')+' · 按用量计费';
    if(!assistantPageHidden&&configured&&auto.checked&&available&&!state.busy&&!assistantJob&&!attempted.has(identity)&&!queued) {
      const key=identity,page=state.page;queued=true;
      queueMicrotask(()=>{
        queued=false;
        if(key!==identity||page!==state.page){sync();return;}
        if(!button.disabled&&auto.checked)run();
      });
    }
  }
  function renderRows() {
    for(const entry of readingList.children) {
      const index=Number(entry.dataset.index)+1,button=entry.querySelector('.reading-row');
      if(!button)continue;
      const record=usable(state.page?.characters[index-1]||{})?reviews.get(index):null;
      if(record&&renderedReviews.get(entry)===record)continue;
      entry.querySelectorAll('.reading-ai-summary,.reading-ai-details').forEach(node=>node.remove());
      renderedReviews.delete(entry);
      const glyph=button.querySelector('.reading-glyph'),gloss=button.querySelector('.reading-gloss');
      if(!Object.hasOwn(button.dataset,'ocrCharacter')) {
        button.dataset.ocrCharacter=glyph.textContent;button.dataset.ocrGloss=gloss.textContent;
      }
      glyph.textContent=button.dataset.ocrCharacter;gloss.textContent=button.dataset.ocrGloss;
      delete entry.dataset.aiStatus;button.setAttribute('aria-label',button.dataset.ocrLabel);
      if(!record)continue;
      const {row,response}=record,item=state.page?.characters[index-1],original=item?.candidates[0];
      const chosen=item?.candidates.find(candidate=>candidate.unicode===row.suggested_unicode);
      const same=chosen?.unicode===original?.unicode;
      entry.dataset.aiStatus=chosen?(same?'same':'different'):'abstain';
      const summary=upgradeElement('span','','reading-ai-summary');
      if(chosen||original) {
        glyph.textContent=(chosen||original).character;
        gloss.textContent=readingGloss(chosen?{...chosen,definitions:row.definitions||[]}:original,{});
      }
      summary.textContent=chosen?(row.visual_assessment==='none'?'DS：候选均不匹配 · 待复核':
        response.images_uploaded?'DS看图候选 · 待核实':'DS暂定候选 · 待核实'):'DS未选定，暂列OCR候选 · 待核实';
      const label='第'+index+'字 '+glyph.textContent+'，'+gloss.textContent+'。'+summary.textContent;
      gloss.append(summary);button.setAttribute('aria-label',label);
      const details=upgradeElement('details','','reading-ai-details');
      details.append(upgradeElement('summary','AI依据与出处'));
      const refs=row.evidence_ids||[];
      details.append(upgradeElement('p',(row.reason||'依据不足，请核对原图。')+(refs.length?' ['+refs.join('] [')+']':'')));
      if(chosen&&!same)details.append(upgradeElement('p','原OCR首选：'+original.character+' '+original.unicode,'upgrade-note'));
      for(const word of response.word_matches||[])if(word.indices?.[0]===index) {
        details.append(upgradeElement('p','相邻词语（待核实）：'+word.character+' · '+
          (word.definitions||[]).map(item=>item.text).join('；'),'assistant-word'));
      }
      appendAssistantEvidence(details,(response.evidence||[]).filter(item=>refs.includes(item.id)||
        item.id.startsWith('G'+index+'C')),{collapsible:false});
      if(response.external_network_used)details.append(upgradeElement('p','云端模型：'+response.model,'upgrade-note'));
      entry.append(details);
      renderedReviews.set(entry,record);
    }
    const lines=new Map(),assistance=[];
    for(const item of state.page?.characters||[]) {
      const record=usable(item)?reviews.get(item.index+1):null,original=item.candidates[0];
      const chosen=record&&item.candidates.find(candidate=>candidate.unicode===record.row.suggested_unicode);
      const candidate=record?(chosen||original):null;
      const character=candidate?.character||(needsReview(item)?'□':original.character);
      if(!lines.has(item.line_index))lines.set(item.line_index,[]);
      lines.get(item.line_index).push(character);
      const button=glyphResults.querySelector('[data-index="'+item.index+'"]');
      if(button){button.querySelector('span').textContent=character;button.setAttribute('aria-label','第'+(item.index+1)+'字：'+character+(record?'（AI辅助，待核实）':''));}
      if(record)assistance.push({index:item.index+1,suggested_unicode:chosen?.unicode||null,
        displayed_unicode:candidate.unicode,character,definitions:chosen?(record.row.definitions||[]):(original.definitions||[]),
        reason:record.row.reason||'',evidence_ids:record.row.evidence_ids||[],evidence:record.response.evidence||[],
        visual_assessment:record.row.visual_assessment||null,images_uploaded:Boolean(record.response.images_uploaded),
        selection_status:record.row.selection_status||'provisional',basis:record.row.basis||null,
        model:record.response.model,external_network_used:Boolean(record.response.external_network_used),requires_manual_verification:true});
    }
    state.readingAssistance=assistance;
    transcript.value=[...lines.values()].map(chars=>chars.join('')).join('\n');
    document.dispatchEvent(new Event('readingassistancechange'));
  }
  function drawBatch(response) {
    for(const row of response.decisions||[])reviews.set(row.index,{row,response});
    renderRows();
  }
  async function run() {
    if(button.disabled||!claimAssistant(panel))return;
    attempted.add(identity);
    const version=++sequence,key=identity,page=state.page,background=context.value.trim();
    const imageMode=useImages.checked,sourceImage=state.requestImage;
    const targets=page.characters.filter(usable);let done=0,selected=0,viewed=0;
    busy=true;completed=false;reviews.clear();renderRows();panel.setAttribute('aria-busy','true');sync();
    try {
      for(let offset=0;offset<targets.length;offset+=6) {
        if(version!==sequence)break;
        const batch=targets.slice(offset,offset+6),first=batch[0].index,last=batch.at(-1).index;
        const scope=page.characters.filter(item=>usable(item)&&(batch.includes(item)||item.index===first-1||item.index===last+1));
        request=new AbortController();message.textContent=(imageMode?'DS正在看图对照 ':'正在联读 ')+(done+1)+'–'+(done+batch.length)+' / '+targets.length+' 字…';
        const response=await upgradeRequest('/assistant/page',{
          items:scope.map(item=>({index:item.index+1,observation:item.observation})),
          target_indices:batch.map(item=>item.index+1),direction:page.direction,context:background,consent_cloud_text:true,
          ...(imageMode?{consent_cloud_images:true,image_base64:sourceImage}:{}),
        },{signal:request.signal,timeout:imageMode?75000:45000});
        if(version!==sequence||key!==identity||page!==state.page)return;
        if(response.status!=='assisted'){
          message.textContent=(done?'已完成 '+done+' 字，本批未完成。':'本批联读未完成。')+
            (response.status==='unverified_response'?'云端回复未通过引用校验。':response.answer||'未获得有效的云端回复。')+
            '已停止后续批次，请核对资料或手动重试。';return;
        }
        const indices=new Set(batch.map(item=>item.index+1));
        const decisions=(Array.isArray(response.decisions)?response.decisions:[]).filter(row=>
          row&&indices.has(row.index)&&response.decisions.filter(other=>other?.index===row.index).length===1);
        drawBatch({...response,decisions});done+=batch.length;
        selected+=decisions.filter(row=>batch.find(item=>item.index+1===row.index).candidates.some(
          candidate=>candidate.unicode===row.suggested_unicode)).length;
        if(response.images_uploaded)viewed+=batch.length;
      }
      if(version===sequence){completed=true;message.textContent=(viewed===done?'DS已看图对照 ':'已联读 ')+done+' 字 · '+
        (selected?'DS暂定候选 '+selected+' 字':'未获得有效DS候选')+
        (selected<done?'，'+(done-selected)+' 字沿用OCR候选':'')+'，待核实。';}
    } catch(error) {if(version===sequence&&error.name!=='AbortError')message.textContent='已完成 '+done+' 字。'+error.message+' 后续批次已停止。';}
    finally {if(version===sequence){busy=false;panel.removeAttribute('aria-busy');releaseAssistant(panel);sync();}}
  }
  button.addEventListener('click',run);
  window.addEventListener('pagehide',()=>{
    if(busy){cancel(false);message.textContent='已停止等待，已完成结果保留；返回后可手动重新联读。';sync();}
  });
  stop.addEventListener('click',()=>{cancel(false);message.textContent='已停止等待，已完成结果保留；不会提交后续批次。';sync();});
  context.addEventListener('input',()=>{cancel();attempted.add(identity);sync();});
  useImages.addEventListener('change',()=>{cancel();attempted.add(identity);message.textContent=useImages.checked?
    '图片辅助已开启，下次联读将发送原图缩略图和字框对照图。':'图片辅助已关闭，下次联读仅发送文字。';sync();});
  auto.addEventListener('change',()=>{
    if(auto.checked){attempted.delete(identity);message.textContent='已开启自动联读。';}
    else{if(busy)cancel(false);message.textContent='已关闭自动联读，可手动点击“AI联读”。';}
    sync();
  });
  getAssistantStatus().then(status=>{
    configured=status.configured;
    panel.querySelector('#pageAIConfigStatus').textContent=configured?'云端已配置 · '+status.model:status.message;
    if(!configured)autoHint.textContent=status.message||'云端未配置。';
    button.title=configured?'对照字形与词典联读，按云端用量计费':status.message;
    sync();
  });
  document.addEventListener('readingresultsrendered',renderRows);
  document.addEventListener('candidateassisted',event=>{
    const {item,observation,response}=event.detail;
    if(state.busy||state.page?.characters[item.index]!==item||item.observation!==observation||!usable(item))return;
    const chosen=(response.evidence||[]).find(entry=>entry.unicode===response.suggested_unicode);
    reviews.set(item.index+1,{response,row:{index:item.index+1,suggested_unicode:response.suggested_unicode,
      definitions:chosen?.definitions||[],reason:response.answer,evidence_ids:response.evidence_ids||[]}});
    renderRows();
  });
  document.addEventListener('recognitionstatechange',sync);document.addEventListener('assistantactivity',sync);sync();
}

function initLearningAssistant() {
  const panel=upgradeElement('details','','upgrade-section');panel.id='learningAssistant';
  panel.innerHTML='<summary>AI识字讲解</summary><p class="upgrade-note">选择一个候选，学习它的字义、历史拟音与真实词例。点击后发送文字资料到华为云，按用量计费。</p><form id="learningForm"><label>学习哪个候选<select id="learningCode" required></select></label><label>想了解什么<input id="learningQuestion" maxlength="200" minlength="2" required value="讲解字义、拟音和词例，给我一道自测题。"></label><div class="assistant-prompts"><button type="button" data-question="这个字有哪些含义？怎样结合已有词例区分？">区分字义</button><button type="button" data-question="解释资料中的历史拟音；提供一个注明为学习联想的记忆方法。">拟音与记忆</button><button type="button" data-question="根据真实词例出一道释义选择题，附答案与资料编号。">出题练一练</button></div><button id="learnWithAI" type="submit" disabled>生成识字讲解</button></form><p id="learningStatus" role="status" aria-live="polite"></p><div id="learningResults"></div>';
  document.querySelector('#candidateAssistant').after(panel);
  const form=panel.querySelector('form'),select=panel.querySelector('select'),input=panel.querySelector('input');
  const button=panel.querySelector('#learnWithAI'),message=panel.querySelector('#learningStatus'),output=panel.querySelector('#learningResults');
  let configured=false,current=null,signature=null,request=null,sequence=0,busy=false,blocked=false;
  function invalidate() {sequence++;request?.abort();busy=false;releaseAssistant(panel);output.replaceChildren();message.textContent='';panel.removeAttribute('aria-busy');}
  function sync() {
    const item=state.page?.characters[state.activeIndex],unavailable=Boolean(state.busy||item?.rejected||item?.inference_pending);
    if(current!==item||signature!==item?.observation?.signature||blocked!==unavailable){
      current=item;signature=item?.observation?.signature;blocked=unavailable;invalidate();
      select.replaceChildren(...(item?.candidates||[]).slice(0,3).map((row,index)=>new Option('候选 '+(index+1)+' · '+row.character+' '+row.unicode,row.unicode)));
    }
    button.disabled=assistantPageHidden||!configured||blocked||busy||Boolean(assistantJob&&assistantJob!==panel)||!select.value;
    button.textContent=busy?'正在生成讲解…':'生成识字讲解';
    select.disabled=busy||blocked||!select.options.length;input.disabled=busy||blocked;
    for(const prompt of panel.querySelectorAll('[data-question]'))prompt.disabled=busy||blocked||!select.value;
  }
  for(const prompt of panel.querySelectorAll('[data-question]'))prompt.addEventListener('click',()=>{input.value=prompt.dataset.question;invalidate();sync();});
  select.addEventListener('change',()=>{invalidate();sync();});input.addEventListener('input',()=>{invalidate();sync();});
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(button.disabled||!claimAssistant(panel))return;
    const version=++sequence;request=new AbortController();busy=true;sync();output.replaceChildren();panel.setAttribute('aria-busy','true');
    message.textContent='正在查找字典词例并生成讲解…';
    try {
      const result=await upgradeRequest('/assistant/learn',{unicode:select.value,question:input.value.trim(),consent_cloud_text:true},
        {signal:request.signal,timeout:45000});
      if(version!==sequence)return;
      message.textContent='讲解针对所选候选，原图识读仍待核实。';appendAssistantAnswer(output,result);appendAssistantEvidence(output,result.evidence);
    }catch(error){if(version===sequence&&error.name!=='AbortError')message.textContent=error.message;}
    finally{if(version===sequence){busy=false;panel.removeAttribute('aria-busy');releaseAssistant(panel);sync();}}
  });
  getAssistantStatus().then(status=>{configured=status.configured;sync();});
  window.addEventListener('pagehide',()=>{
    if(busy){invalidate();message.textContent='已停止等待，返回后可重新生成讲解。';sync();}
  });
  document.addEventListener('recognitionstatechange',sync);document.addEventListener('assistantactivity',sync);sync();
}

document.addEventListener('DOMContentLoaded',()=>{
  if(document.querySelector('#recognizePanel')){initCandidateAssistant();initPageAssistant();initLearningAssistant();}
});
