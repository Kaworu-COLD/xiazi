'use strict';

function upgradeElement(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

async function upgradeRequest(url, payload, {signal, timeout=20000}={}) {
  const controller=new AbortController();
  const cancel=()=>controller.abort();
  signal?.addEventListener('abort',cancel,{once:true});
  if(signal?.aborted)cancel();
  let timedOut=false;
  const timer=setTimeout(()=>{timedOut=true;controller.abort();},timeout);
  try {
    const options=payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{};
    const response=await fetch(url,{...options,signal:controller.signal});
    const result=await response.json().catch(error=>{
      if(error.name==='AbortError')throw error;
      throw new Error('服务返回了无法读取的内容，请重试。');
    });
    if(!response.ok)throw new Error(result.error||'操作失败，请重试。');
    return result;
  } catch(error) {
    if(timedOut)throw new Error('请求超时，请先刷新核对结果，再决定是否重试。');
    if(error instanceof TypeError)throw new Error('无法连接本机服务，请确认应用已启动。');
    throw error;
  } finally {clearTimeout(timer);signal?.removeEventListener('abort',cancel);}
}

function initReviewNavigation() {
  const nav=document.querySelector('header nav[aria-label="主导航"]');
  if(!nav||nav.querySelector('a[href="/review"]'))return;
  const link=upgradeElement('a','纠错审核');
  link.href='/review';link.title='核对改字与词典出处';
  nav.append(link);
}

function initCorrections() {
  const label = upgradeElement('label', '', 'polarity-control');
  label.append(upgradeElement('span','识别方式'));
  const mode = document.createElement('select'); mode.id = 'recognitionMode'; mode.setAttribute('aria-label','识别方案');
  mode.add(new Option('自动择优','adaptive')); mode.add(new Option('基础识别','cnn')); mode.add(new Option('字形融合','hybrid'));
  mode.title='字形择优已在扫描字样上验证改善；浅刻照片仍需复核。';
  label.append(mode); document.querySelector('#recognitionOptions').append(label);
  const rejectionLabel=upgradeElement('label','','polarity-control');
  rejectionLabel.append(upgradeElement('span','复核策略'));
  const rejectionMode=document.createElement('select');rejectionMode.id='rejectionMode';rejectionMode.setAttribute('aria-label','复核策略');
  rejectionMode.add(new Option('常规复核','standard'));rejectionMode.add(new Option('严格字形 · 多留空','strict_shape'));
  rejectionLabel.append(rejectionMode);document.querySelector('#recognitionOptions').append(rejectionLabel);
  rejectionMode.addEventListener('change',()=>{if(state.image&&!state.busy)recognizePage();});
  const availableModes=(adaptive,hybrid)=>{
    mode.querySelector('[value="adaptive"]').disabled=!adaptive;
    mode.querySelector('[value="hybrid"]').disabled=!hybrid;
    if(mode.selectedOptions[0]?.disabled)mode.value='cnn';
  };
  upgradeRequest('/health').then(health => {
    availableModes(health.adaptive_retrieval_available,health.template_fusion_available);
  }).catch(() => {availableModes(false,false);});
  mode.addEventListener('change', () => {if (state.image && !state.busy) recognizePage();});
  const section = upgradeElement('details', '', 'upgrade-section'); section.id = 'correctionPanel';
  section.innerHTML = '<summary>提交纠错证据</summary><p id="correctionTarget" class="upgrade-note"></p><form id="correctionForm"><label>正确字码或西夏字<input id="correctedCode" required maxlength="12" placeholder="U+185F9"></label><button type="button" id="findCorrectionSource">查找条目出处</button><label>字典来源<select id="correctionSource" required><option value="">请先查找字码</option></select></label><p id="correctionDefinition" class="upgrade-note"></p><label>核对说明<textarea id="correctionNote" required minlength="2" maxlength="1000"></textarea></label><label class="check-label"><input id="correctionConsent" type="checkbox" required>同意在本机保存整张识别输入图及证据（图片可能已缩放压缩）</label><button type="submit" id="saveCorrection">提交待审核</button></form><p id="correctionMessage" role="status"></p>';
  document.querySelector('.evidence').append(section);
  let verifiedCode = null, lookupVersion = 0, currentObservation=null, saving=false, sourceRequest=null;
  const correctionForm=document.querySelector('#correctionForm');
  const sourceSelect = document.querySelector('#correctionSource');
  const message = document.querySelector('#correctionMessage');
  const codeInput = document.querySelector('#correctedCode');
  const clearSource = () => {verifiedCode=null; sourceSelect.replaceChildren(new Option('请先查找字码','')); document.querySelector('#correctionDefinition').textContent='';};
  codeInput.addEventListener('input', () => {lookupVersion++;sourceRequest?.abort();clearSource();message.textContent='';});
  document.querySelector('#findCorrectionSource').addEventListener('click', async () => {
    const version = ++lookupVersion;
    const observation=currentObservation;
    sourceRequest?.abort();sourceRequest=new AbortController();
    clearSource(); message.textContent='正在核对字典…';
    try {
      const raw = codeInput.value.trim();
      const code = Array.from(raw).length === 1 ? 'U+' + raw.codePointAt(0).toString(16).toUpperCase() : raw.toUpperCase();
      if (!/^U\+[0-9A-F]{4,6}$/.test(code)) throw new Error('请输入一个西夏字或有效的Unicode字码。');
      const result = await upgradeRequest('/search?q='+encodeURIComponent(code)+'&kind=character',null,{signal:sourceRequest.signal});
      if (version!==lookupVersion||observation!==currentObservation) return;
      const entry = result.results.find(row=>row.unicode===code);
      if (!entry?.source_records?.some(row=>row.record_id)) throw new Error('没有找到可引用的独立字头来源，暂不能提交确定标签。');
      verifiedCode=code;
      sourceSelect.replaceChildren(...entry.source_records.filter(row=>row.record_id).map(row=>new Option(sourceDescription(row)||row.record_id,row.record_id)));
      document.querySelector('#correctionDefinition').textContent=entry.definitions.map(row=>row.text).join('；');
      message.textContent='请对照原图和来源核对，提交不等于已获专家确认。';
    } catch(error) {if(version===lookupVersion&&error.name!=='AbortError') message.textContent=error.message;}
  });
  document.querySelector('#correctionForm').addEventListener('submit', async event => {
    event.preventDefault();
    const item=state.page?.characters[state.activeIndex];
    if(saving||state.busy)return;
    if (!item?.observation||item.observation!==currentObservation||!state.requestImage||!verifiedCode||!sourceSelect.value) {message.textContent='请先识别图片、选中字框并查找正确字码的来源。';return;}
    const observation=item.observation;
    const payload={image_base64:state.requestImage,observation,corrected_unicode:verifiedCode,
      source_record_id:sourceSelect.value,note:document.querySelector('#correctionNote').value,
      consent_save_image:document.querySelector('#correctionConsent').checked};
    saving=true;sync();
    try {
      await upgradeRequest('/corrections',payload,{timeout:90000});
      if(currentObservation!==observation)return;
      message.textContent='已保存到本机待审核区，未加入训练。';
      document.querySelector('#correctionConsent').checked=false;
    } catch(error) {if(currentObservation===observation)message.textContent=error.message;} finally {saving=false;sync();}
  });
  const reasons={abnormal_ink_density:'字形密度异常',low_model_score:'候选分数偏低',ambiguous_candidates:'候选接近',weak_template_match:'字形模板相似度偏低',model_template_disagreement:'模型与模板意见不一致',model_retrieval_disagreement:'模型与检索字形意见不一致',selected_candidate_low_score:'首选分数偏低',weak_direct_shape_match:'与标准字形差异较大'};
  const warning=upgradeElement('p','','uncertainty-warning'); warning.id='uncertaintyWarning';
  document.querySelector('#notice').after(warning);
  const sync=()=>{
    const item=state.page?.characters[state.activeIndex];
    if(currentObservation!==(item?.observation||null)) {
      currentObservation=item?.observation||null;lookupVersion++;sourceRequest?.abort();
      correctionForm.reset();clearSource();message.textContent='';
    }
    document.querySelector('#correctionTarget').textContent=item?'当前：第 '+(item.index+1)+' 字 · 框 '+item.bbox_xyxy.join(', '):'尚未选择识别字框';
    for(const field of correctionForm.elements)field.disabled=state.busy||saving||!item?.observation;
    mode.disabled=state.busy;
    rejectionMode.disabled=state.busy;
    warning.textContent=item?.uncertainty?.decision==='abstain'?'暂不确定：'+item.uncertainty.flags.map(flag=>reasons[flag]||flag).join('、')+'。阈值未经独立校准，不能据此保证未知字已被排除。':'';
    if(item?.uncertainty?.decision!=='abstain'&&item?.uncertainty?.shape_warnings?.length)warning.textContent='与标准字形差异较大，请回查原图；这既可能是书体差异，也可能是识别错误。';
  };
  document.addEventListener('recognitionstatechange',sync);
  sync();
}

function initEvidenceQA() {
  const section=upgradeElement('details','','upgrade-section evidence-qa');
  section.innerHTML='<summary>有据问答</summary><form id="evidenceQuestionForm"><label>研学问题<input id="evidenceQuestion" required minlength="2" maxlength="200" placeholder="西夏都城在哪里？"></label><button type="submit">查找依据</button></form><p id="evidenceAnswerStatus" role="status"></p><div id="evidenceAnswers"></div>';
  document.querySelector('.library-heading').after(section);
  const modeLabel=upgradeElement('label','回答方式');
  const mode=document.createElement('select');mode.id='evidenceAnswerMode';
  mode.add(new Option('本地资料摘录','local'));mode.add(new Option('DeepSeek辅助回答 · 云端','cloud'));
  mode.options[1].disabled=true;modeLabel.append(mode);
  section.querySelector('form label').after(modeLabel);
  const cloudNote=upgradeElement('p','','upgrade-note');cloudNote.id='evidenceCloudNote';
  section.querySelector('form').after(cloudNote);
  cloudNote.hidden=true;
  mode.addEventListener('change',()=>{cloudNote.hidden=mode.value!=='cloud';});
  getAssistantStatus().then(status=>{
    mode.options[1].disabled=!status.configured;
    cloudNote.textContent=status.configured?'将发送本次问题及相关资料，按接口用量计费。':status.message;
    cloudNote.title=status.model||'';
  });
  let sequence=0, request=null;
  const form=section.querySelector('form'), input=section.querySelector('input'), button=section.querySelector('button');
  const status=section.querySelector('#evidenceAnswerStatus'), result=section.querySelector('#evidenceAnswers');
  const invalidate=()=>{
    sequence++;request?.abort();button.disabled=false;button.textContent='查找依据';form.removeAttribute('aria-busy');
    status.textContent='';result.replaceChildren();
  };
  input.addEventListener('input',invalidate);mode.addEventListener('change',invalidate);
  section.querySelector('form').addEventListener('submit',async event=>{
    event.preventDefault();
    const question=input.value.trim();
    if(question.length<2){status.textContent='请输入至少两个字的问题。';return;}
    const current=++sequence;request?.abort();request=new AbortController();
    button.disabled=true;button.textContent='查找中…';form.setAttribute('aria-busy','true');
    const cloud=mode.value==='cloud';
    status.textContent=cloud?'正在检索依据并请求云端回答…':'正在查找本地资料…';result.replaceChildren();
    try {
      const response=await upgradeRequest(cloud?'/assistant/ask':'/study/ask',
        cloud?{question,consent_cloud_text:true}:{question},{signal:request.signal,timeout:cloud?45000:20000});
      if(current!==sequence)return;
      status.textContent=response.message+(response.external_network_used?'':'（本地摘录，未经专家审校）');
      if(response.answer)appendAssistantAnswer(result,response);
      for(const item of response.excerpts) {
        const article=upgradeElement('article','','qa-excerpt');
        const link=upgradeElement('a',(item.id?'['+item.id+'] ':'')+item.title+' · '+item.heading);link.href=item.article_url;
        article.append(link,upgradeElement('blockquote',item.text));
        for(const source of item.citations) {
          const citation=upgradeElement('a',source.publisher+' · '+source.title);
          citation.href=source.url;citation.target='_blank';citation.rel='noopener noreferrer';
          article.append(upgradeElement('p','出处：'),citation);
        }
        result.append(article);
      }
    } catch(error){if(current===sequence&&error.name!=='AbortError')status.textContent=error.message;}
    finally {if(current===sequence){button.disabled=false;button.textContent='查找依据';form.removeAttribute('aria-busy');}}
  });
}

async function initReview() {
  const index=document.querySelector('#reviewIndex'), detail=document.querySelector('#reviewDetail'), status=document.querySelector('#reviewMessage');
  let selected=null, records=[], loadVersion=0, loading=null, saving=false;
  const refresh=document.querySelector('#refreshReviews');
  const filter=document.createElement('select');filter.id='reviewFilter';filter.setAttribute('aria-label','审核状态');
  for(const [value,label] of [['all','全部记录'],['pending','待审核'],['approved','已通过'],['rejected','已驳回']])filter.add(new Option(label,value));
  document.querySelector('.upgrade-actions').prepend(filter);
  const statusNames={pending:'待审核',approved:'已通过',rejected:'已驳回'};
  function drawRecords() {
    const visible=records.filter(record=>filter.value==='all'||record.status===filter.value);
    const active=visible.find(record=>record.id===selected)||visible[0];
    selected=active?.id||null;
    const fragment=document.createDocumentFragment();
    for(const record of visible) {
      const button=upgradeElement('button',record.payload.correction.unicode+' · '+statusNames[record.status]);
      button.type='button';button.disabled=saving;button.setAttribute('aria-pressed',String(selected===record.id));
      button.addEventListener('click',()=>{if(saving)return;selected=record.id;for(const other of index.children)other.setAttribute('aria-pressed',String(other===button));render(record);});
      fragment.append(button);
    }
    index.replaceChildren(fragment);detail.replaceChildren();
    status.textContent=records.length?'共 '+records.length+' 条 · 待审核 '+records.filter(record=>record.status==='pending').length+' 条 · 当前显示 '+visible.length+' 条':'暂无纠错记录';
    if(active)render(active);
    else detail.append(upgradeElement('p',records.length?'没有符合此状态的记录。':'提交纠错证据后，可在此核对图片与出处。','upgrade-note'));
  }
  async function load() {
    const version=++loadVersion;loading?.abort();loading=new AbortController();
    refresh.disabled=true;status.textContent='正在读取本机记录…';
    try {
      const result=await upgradeRequest('/corrections',null,{signal:loading.signal});
      if(version!==loadVersion)return;
      records=result.records;drawRecords();
    } catch(error) {
      if(version===loadVersion&&error.name!=='AbortError')status.textContent=error.message;
    } finally {
      if(version===loadVersion)refresh.disabled=saving;
    }
  }
  filter.addEventListener('change',()=>{if(!saving)drawRecords();});
  function render(record) {
    detail.replaceChildren();
    const data=record.payload, snapshot=data.observation;
    const heading=upgradeElement('h2',data.correction.unicode);
    heading.append(upgradeElement('span',data.correction.character,'review-title-glyph'));
    detail.append(heading,upgradeElement('p','字框坐标：'+snapshot.bbox_xyxy.join(', ')));
    const image=upgradeElement('img','','review-image');image.src='/corrections/image?id='+encodeURIComponent(record.id);image.alt='提交纠错时保存的整张识别输入图，可能已缩放压缩';
    const imageStatus=upgradeElement('p','','upgrade-note');imageStatus.setAttribute('role','status');
    image.addEventListener('error',()=>{imageStatus.textContent='证据图片读取失败，请刷新后核对。';});
    const crop=upgradeElement('canvas','','review-crop');
    image.addEventListener('load',()=>{const [l,t,r,b]=snapshot.bbox_xyxy;crop.width=r-l;crop.height=b-t;crop.getContext('2d').drawImage(image,l,t,r-l,b-t,0,0,r-l,b-t);});
    detail.append(image,crop,imageStatus,upgradeElement('p','原候选：'+snapshot.candidates.map(row=>row.unicode+' '+row.character).join('；'),'review-text'),
      upgradeElement('p','模型SHA256：'+snapshot.checkpoint_sha256),upgradeElement('p','识别输入图SHA256：'+snapshot.image_sha256),
      upgradeElement('p','提交说明：'+data.note));
    const source=data.correction.source_record;
    detail.append(upgradeElement('p','字典出处：'+[source.source_id,source.dictionary_entry_id?'字头'+source.dictionary_entry_id:'',source.pdf_page?'PDF第'+source.pdf_page+'页':'',source.printed_page?'书内第'+source.printed_page+'页':'',source.record_id].filter(Boolean).join(' · ')));
    const raw=upgradeElement('details','','review-raw');
    raw.append(upgradeElement('summary','原始出处字段'),upgradeElement('p',JSON.stringify(source),'review-text'));detail.append(raw);
    const events=upgradeElement('ol','','review-events');
    for(const event of record.events)events.append(upgradeElement('li',event.timestamp+' · '+event.actor+' · '+event.action+' · '+event.note));
    detail.append(events);
    const form=upgradeElement('form');
    form.innerHTML='<label>审核人<input name="reviewer" required minlength="2" maxlength="80"></label><label>证据核对与处理说明<textarea name="note" required minlength="2" maxlength="1000"></textarea></label><label>处理结果<select name="status"><option value="approved">通过人工核对</option><option value="rejected">驳回</option><option value="pending">撤回到待审核</option></select></label><label class="check-label"><input name="checked" type="checkbox" required>已对照原图与条目出处</label><button type="submit">保存审核记录</button>';
    form.elements.status.value=record.status==='pending'?'approved':record.status;
    form.addEventListener('submit',async event=>{
      event.preventDefault();if(saving)return;
      const payload={id:record.id,version:record.version,status:form.elements.status.value,
        reviewer:form.elements.reviewer.value,note:form.elements.note.value,evidence_checked:form.elements.checked.checked};
      saving=true;refresh.disabled=true;filter.disabled=true;
      for(const field of form.elements)field.disabled=true;
      for(const button of index.children)button.disabled=true;
      try {await upgradeRequest('/corrections/review',payload);await load();}
      catch(error){status.textContent=error.message;}
      finally {
        saving=false;refresh.disabled=false;filter.disabled=false;
        for(const field of form.elements)field.disabled=false;
        for(const button of index.children)button.disabled=false;
      }
    });detail.append(form);
  }
  refresh.addEventListener('click',()=>{if(!saving)load();});
  await load();
}

initReviewNavigation();
if(document.querySelector('#recognizePanel'))initCorrections();
if(document.querySelector('#knowledgePanel')&&!document.querySelector('#studyAssistant'))initEvidenceQA();
if(document.querySelector('#reviewIndex'))initReview().catch(error=>{document.querySelector('#reviewMessage').textContent=error.message;});
