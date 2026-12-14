'use strict';

function orderEditedCharacters(items,direction) {
  const vertical=direction==='vertical', groups=[];
  const across=item=>vertical?[(item.bbox_xyxy[0]),item.bbox_xyxy[2]]:[item.bbox_xyxy[1],item.bbox_xyxy[3]];
  const center=item=>{const [a,b]=across(item);return(a+b)/2;};
  const sorted=[...items].sort((a,b)=>(vertical?-1:1)*(center(a)-center(b)));
  for(const item of sorted) {
    const [a,b]=across(item);
    let best=null,bestRatio=0;
    for(const group of groups) {
      const ratio=Math.max(0,Math.min(b,group.end)-Math.max(a,group.start))/Math.min(b-a,group.end-group.start);
      if(ratio>.4&&ratio>bestRatio){best=group;bestRatio=ratio;}
    }
    if(best){best.items.push(item);best.start=Math.max(best.start,a);best.end=Math.min(best.end,b);}
    else groups.push({start:a,end:b,items:[item]});
  }
  groups.sort((a,b)=>(vertical?-1:1)*((a.start+a.end)-(b.start+b.end)));
  let index=0;
  return groups.flatMap((group,line)=>group.items.sort((a,b)=>vertical?a.bbox_xyxy[1]-b.bbox_xyxy[1]:a.bbox_xyxy[0]-b.bbox_xyxy[0]).map(item=>({...item,index:index++,line_index:line})));
}

function createPageHistory(maxEntries=8,maxBytes=8*1024*1024) {
  const entries=[];let bytes=0;
  return {
    push(page){const snapshot=structuredClone(page),size=JSON.stringify(snapshot).length*2;entries.push({page:snapshot,size});bytes+=size;while(entries.length>maxEntries||(entries.length>1&&bytes>maxBytes))bytes-=entries.shift().size;},
    pop(){const entry=entries.pop();if(!entry)return;bytes-=entry.size;return entry.page;},
    clear(){entries.length=0;bytes=0;},
    get length(){return entries.length;},get bytes(){return bytes;}
  };
}

function reportEscape(value) {return String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));}
function readingReportHTML(record,image,font) {
  const escape=reportEscape;
  const rows=record.page.characters.map(item=>{
    const pending=item.rejected||item.status==='abstained'||!item.candidates.length;
    const assistance=!item.rejected&&!item.inference_pending&&(record.page.reading_assistance||[]).find(row=>row.index===item.index+1);
    const chosen=assistance&&item.candidates.find(candidate=>candidate.unicode===assistance.suggested_unicode);
    const ai=assistance?'<div class="candidate"><b>DS暂定候选：'+(chosen?'<span class="tangut">'+escape(chosen.character)+'</span> '+escape(chosen.unicode):'未选定，暂列OCR候选')+' · 待核实</b><p>'+escape(assistance.reason)+'</p><p class="source">'+escape(assistance.model||'云端辅助')+((assistance.evidence_ids||[]).length?' · 引用：'+escape(assistance.evidence_ids.join('、')):'')+'</p></div>':'';
    const alternatives=item.candidates.map((candidate,index)=>{
      const definitions=(candidate.definitions||[]).map(row=>escape(row.text)).join('；')||'暂无独立字头释义';
      const sources=(candidate.source_records||[]).map(source=>escape([source.source_id,source.dictionary_entry_id?'字头'+source.dictionary_entry_id:'',source.pdf_page?'PDF第'+source.pdf_page+'页':'',source.printed_page?'书内第'+source.printed_page+'页':'',source.record_id,source.source_url].filter(Boolean).join(' · '))).join('<br>')||'暂无独立出处';
      return '<div class="candidate"><b class="tangut">'+escape(candidate.character)+'</b> 候选 '+(index+1)+' · '+escape(candidate.unicode)+'<p>'+definitions+'</p><p class="source">'+sources+'</p></div>';
    }).join('');
    return '<tr><th scope="row">'+(item.index+1)+'</th><td>'+escape(item.bbox_xyxy.join(', '))+'</td><td>'+(ai?'AI辅助 · 待核实':pending?'待核实 / 留空':'模型候选 · 待核对')+(item.manually_edited?' · 字框已编辑':'')+'</td><td>'+ai+alternatives+'</td></tr>';
  }).join('');
  const draft=record.page.text?'<h2>全文草稿（待核实）</h2><p class="tangut" style="white-space:pre-wrap">'+escape(record.page.text)+'</p>':'';
  const notice=(record.page.reading_assistance||[]).length?'草稿含OCR候选与DS暂定建议，均待人工核实；字典释义不等于整段译文。':'模型候选未经逐字人工核实；待核实处保留空缺，字典释义不等于整段译文。';
  return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>夏字有据 · 识读报告</title><style>@font-face{font-family:Tangut;src:url("'+font+'")}*{box-sizing:border-box;letter-spacing:0}body{font:14px/1.7 "Microsoft YaHei",sans-serif;color:#242b2b;margin:24px auto;padding:0 20px;max-width:1200px}h1{font-size:24px}.tangut{font:30px Tangut,serif}p{margin:6px 0;overflow-wrap:anywhere}.overview{width:100%;max-height:900px;object-fit:contain}table{width:100%;border-collapse:collapse;table-layout:fixed}th,td{text-align:left;border:1px solid #d8e1dd;padding:10px;vertical-align:top;overflow-wrap:anywhere}th:nth-child(1){width:55px}th:nth-child(2){width:125px}th:nth-child(3){width:145px}.source{font-size:12px;color:#57635d}.candidate+.candidate{border-top:1px solid #d8e1dd;margin-top:10px;padding-top:10px}.notice{color:#923f34}button{padding:8px 14px}@media print{button{display:none}body{margin:0;max-width:none}thead{display:table-header-group}.candidate{break-inside:avoid}}@media(max-width:600px){body{padding:0 10px}table{table-layout:auto}th:nth-child(n){width:auto}}</style><main><button onclick="window.print()">打印 / PDF</button><h1>夏字有据 · 识读报告</h1><p>'+escape(record.file_name)+' · '+escape(record.created_at)+'</p><p class="notice">'+notice+'</p><p>模型 SHA256：'+escape(record.page.checkpoint_sha256)+'</p><p>图片：识别输入图，可能已缩放压缩 · 阅读方向：'+(record.page.direction==='vertical'?'竖排，从右到左':'横排，从左到右')+'</p><img class="overview" src="'+image+'" alt="识别输入图及编号字框">'+draft+'<table><thead><tr><th>编号</th><th>字框坐标</th><th>复核状态</th><th>候选、释义与出处</th></tr></thead><tbody>'+rows+'</tbody></table></main></html>';
}

function downloadWorkbenchFile(blob,name) {
  const link=document.createElement('a'),url=URL.createObjectURL(blob);
  link.href=url;link.download=name;document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}

function initWorkbench() {
  const element=upgradeElement, toolbar=element('section','','box-workbench');
  toolbar.innerHTML='<details id="readingTools" class="reading-tools"><summary>调整与导出</summary><div class="workbench-actions"><button id="editBoxes" type="button" aria-pressed="false">编辑字框</button><button id="compareGlyphs" type="button">字形对比</button><select id="reportFormat" aria-label="报告格式"><option value="html">完整报告 HTML / PDF</option><option value="png">编号图片 PNG</option><option value="json">识读数据 JSON</option></select><button id="exportReading" type="button">导出</button></div><div id="boxEditor" hidden><div class="workbench-actions"><select id="boxEditMode" aria-label="字框操作"><option value="adjust">移动 / 调整</option><option value="add">补充字框</option></select><select id="splitAxis" aria-label="拆分方向"><option value="x">左右拆分</option><option value="y">上下拆分</option></select><label class="split-ratio">拆分位置<input id="splitRatio" type="range" min="10" max="90" value="50" aria-label="拆分位置百分比"></label><button id="splitBox" type="button">拆分</button><button id="mergeBox" type="button">合并下框</button><button id="deleteBox" type="button">删除字框</button><button id="undoBox" type="button" aria-label="撤销字框编辑" title="撤销字框编辑">↶</button></div><details class="box-coordinates"><summary>精确坐标</summary><form id="boxCoordinates"><label>左<input name="left" type="number" min="0" required></label><label>上<input name="top" type="number" min="0" required></label><label>右<input name="right" type="number" min="4" required></label><label>下<input name="bottom" type="number" min="4" required></label><button type="submit">应用坐标</button></form></details></div></details><p id="workbenchMessage" class="upgrade-note" role="status"></p>';
  document.querySelector('.toolbar').after(toolbar);
  toolbar.querySelector('option[value=html]').textContent='完整报告 HTML（可打印）';
  const redetect=element('button','重新自动分框');redetect.id='redetectBoxes';redetect.type='button';redetect.title='重新自动检测整张图片，替换当前字框';redetect.hidden=true;
  toolbar.querySelector('#undoBox').after(redetect);
  redetect.addEventListener('click',()=>{if(!state.busy)recognizePage({redetect:true});});
  const overlay=element('canvas','','box-overlay');overlay.id='boxOverlay';overlay.hidden=true;overlay.setAttribute('aria-label','字框编辑画布');canvas.after(overlay);
  const local={editing:false,page:null,input:null,history:createPageHistory(),gesture:null,exporting:false,wordSequence:0,wordRequest:null,comparisonSequence:0};
  const message=document.querySelector('#workbenchMessage'),editor=document.querySelector('#boxEditor'),mode=document.querySelector('#boxEditMode');
  const retry=element('button','重试未完成'),cancel=element('button','停止等待');retry.id='retryRegions';cancel.id='cancelRecognition';retry.type=cancel.type='button';retry.hidden=cancel.hidden=true;
  const taskActions=element('div','','workbench-actions');taskActions.hidden=true;
  toolbar.append(taskActions);taskActions.append(retry,cancel);
  const operation=element('div','','recognition-progress'),progress=element('progress'),progressText=element('span');operation.id='recognitionProgress';operation.hidden=true;
  progress.setAttribute('aria-label','识字处理进度');progressText.setAttribute('role','status');operation.append(progress,progressText);message.before(operation);
  cancel.addEventListener('click',()=>{const task=state.recognitionTask;if(!task||task.cancelled)return;task.cancelled=true;task.controller.abort();notifyRecognitionState();});
  retry.addEventListener('click',()=>{
    if(state.busy||!state.page)return;
    const targets=state.page.characters.filter(item=>item.inference_pending===true),ids=new Set(targets.map(item=>item.edit_id));
    if(!targets.length)return;
    const items=state.page.characters.map(item=>ids.has(item.edit_id)?{...blank([...item.bbox_xyxy]),edit_id:item.edit_id,manually_edited:item.manually_edited===true}:item);
    applyEdit(items,items.filter(item=>ids.has(item.edit_id)),state.page.characters[state.activeIndex]?.edit_id);
  });
  const coordinates=document.querySelector('#boxCoordinates');
  const comparison=element('details','','comparison-panel');comparison.id='comparisonPanel';
  comparison.innerHTML='<summary>原图与候选字形</summary><label class="compare-zoom">放大<input id="compareZoom" type="range" min="1" max="4" step=".25" value="1" aria-label="字形对比放大倍数"><output id="compareZoomValue">1×</output></label><div id="comparisonGrid" class="comparison-grid"></div>';
  document.querySelector('#candidates').before(comparison);
  const wordPanel=element('details','','word-panel');wordPanel.id='wordLookupPanel';
  wordPanel.innerHTML='<summary>连续字词语联查</summary><form id="wordLookupForm"><label>起始编号<select id="wordStart" aria-label="起始编号"></select></label><label>结束编号<select id="wordEnd" aria-label="结束编号"></select></label><label class="word-trial"><input id="wordTrial" type="checkbox">使用待核实候选试查</label><button type="submit">查找词语</button></form><p id="wordLookupStatus" class="upgrade-note" role="status"></p><div id="wordLookupResults"></div>';
  document.querySelector('#pageResults').append(wordPanel);
  const wordStart=document.querySelector('#wordStart'),wordEnd=document.querySelector('#wordEnd'),wordResults=document.querySelector('#wordLookupResults'),wordStatus=document.querySelector('#wordLookupStatus');

  function remember() {local.history.push(state.page);}
  function uid(item) {if(!item.edit_id)item.edit_id=crypto.randomUUID();return item.edit_id;}
  function blank(box) {return {edit_id:crypto.randomUUID(),bbox_xyxy:box,candidates:[],status:'needs_review',requires_manual_verification:true,manually_edited:true,inference_pending:true};}
  function validBox(box) {const [w,h]=state.page.image_size;return box.every(Number.isInteger)&&box[0]>=0&&box[1]>=0&&box[2]<=w&&box[3]<=h&&box[2]-box[0]>=4&&box[3]-box[1]>=4;}
  function pageMetadata() {
    const page=state.page,quality=page.recognition_quality||{level:'review',recommendation:'请逐字核对字框和候选。'};
    pageCount.textContent=(page.edited_boxes?'当前 ':'检测 ')+page.characters.length+' 字'+(page.truncated?' · 原图还有未处理区域':'');
    pageQuality.className='quality quality-'+quality.level;
    pageQuality.textContent=page.edited_boxes?'字框已编辑':quality.level==='good'?'字框较规则':quality.level==='none'?'未形成字框':'需核对字框';
    pageQuality.title=quality.recommendation;
    selectionLabel.textContent=(page.edited_boxes?'字框已编辑：':'自动识别：')+page.characters.length+' 字 · '+(page.direction==='vertical'?'竖排，从右到左':'横排，从左到右');
  }
  function publish(items,active) {
    const previous=state.page.characters.length;
    state.page.characters=orderEditedCharacters(items,state.page.direction);
    state.page.detected_count+=items.length-previous;state.page.processed_count=items.length;
    state.page.edited_boxes=true;state.page.abstained_count=items.filter(item=>item.status==='abstained').length;
    state.page.recognition_quality={level:'review',recommendation:'字框已人工编辑；候选仍须核对。'};
    pageMetadata();
    state.page.text='';state.activeIndex=-1;candidates.replaceChildren();
    renderGlyphs();state.page.text=transcript.value;
    readingEmpty.hidden=items.length>0;numberedReading.hidden=!items.length;resultDetails.hidden=!items.length;
    if(items.length)focusGlyph(Math.max(0,state.page.characters.findIndex(item=>item.edit_id===active)));
    else{resultState.textContent='当前没有字框';notice.textContent='当前没有字框。';draw();notifyRecognitionState();}
  }
  function lock(value) {
    state.busy=value;
    for(const control of [recognizeButton,fileInput,clearButton,polarityInput,directionInput])control.disabled=value||control===recognizeButton&&!state.image;
    notifyRecognitionState();
  }
  async function applyEdit(items,targets,active,direction=state.page.direction) {
    if(state.busy)return;
    if(items.length>2048){message.textContent='单图最多处理2048个字框，请分图。';return;}
    if(targets.some(item=>!validBox(item.bbox_xyxy))){message.textContent='字框须在图内，宽高均至少4像素。';return;}
    const keys=items.map(item=>item.bbox_xyxy.join(','));
    if(new Set(keys).size!==keys.length){message.textContent='存在完全重复的字框，请调整后重试。';return;}
    const task={controller:new AbortController(),cancelled:false,completed:0,total:targets.length,label:'正在准备字框…'};
    remember();if(targets.length)state.recognitionTask=task;lock(true);state.page.direction=direction;state.page.recognition_settings=recognitionSettings();publish(items,active);
    if(!targets.length){lock(false);message.textContent='字框已删除，可以撤销。';return;}
    message.textContent='正在重新识别 '+targets.length+' 个修改后的字框…';
    const replacements=new Map();
    try {
      for(let start=0;start<targets.length;start+=64){
        if(task.controller.signal.aborted)throw new DOMException('Aborted','AbortError');
        const batch=targets.slice(start,start+64);
        task.label='正在识别字框 '+(start+1)+'–'+(start+batch.length)+' / '+targets.length;message.textContent=task.label+'…';notifyRecognitionState();
        const response=await upgradeRequest('/recognize-regions',{image_base64:state.requestImage,boxes:batch.map(item=>item.bbox_xyxy),...state.page.recognition_settings,direction},{signal:task.controller.signal,timeout:90000});
        if(task.controller.signal.aborted)throw new DOMException('Aborted','AbortError');
        if(response.checkpoint_sha256!==state.page.checkpoint_sha256||!Array.isArray(response.image_size)||response.image_size.join(',')!==state.page.image_size.join(',')||!Array.isArray(response.characters)||response.characters.length!==batch.length||response.characters.some((row,index)=>!Array.isArray(row.candidates)||row.bbox_xyxy?.join(',')!==batch[index].bbox_xyxy.join(',')))throw new Error('模型、图片或字框与本页不一致，请重新识别整张图片。');
        for(const [index,item] of batch.entries())replacements.set(item.edit_id,{...response.characters[index],edit_id:item.edit_id,manually_edited:item.manually_edited===true,inference_pending:false});
        task.completed=replacements.size;notifyRecognitionState();
      }
      message.textContent='已更新 '+targets.length+' 个字框及其候选，识读仍待核实。';
    } catch(error){message.textContent=(task.cancelled?'已停止等待，不再提交后续批次。':error.message)+' 已完成 '+replacements.size+' / '+targets.length+' 个字框；未完成区域保留为空，可重试或撤销。';}
    finally {if(replacements.size)publish(state.page.characters.map(item=>replacements.get(item.edit_id)||item),active);state.recognitionTask=null;lock(false);}
  }
  state.reclassifyEditedPage=async()=>{
    const page=state.page,settings=recognitionSettings(),old=page.recognition_settings;
    const direction=settings.direction==='auto'?page.direction:settings.direction,active=page.characters[state.activeIndex]?.edit_id;
    if(old&&['polarity','recognition_mode','rejection_mode'].every(key=>old[key]===settings[key])&&old.direction!==settings.direction){
      remember();page.direction=direction;page.recognition_settings=settings;publish(page.characters,active);message.textContent='已调整编号顺序，保留手动字框及现有候选。';return;
    }
    const items=page.characters.map(item=>({...blank([...item.bbox_xyxy]),edit_id:uid(item),manually_edited:item.manually_edited===true}));
    await applyEdit(items,items,active,direction);
  };
  function resizeOverlay() {
    overlay.width=canvas.width;overlay.height=canvas.height;
    overlay.style.width=canvas.width+'px';overlay.style.height=canvas.height+'px';drawOverlay();
  }
  function drawOverlay() {
    const context=overlay.getContext('2d');context.clearRect(0,0,overlay.width,overlay.height);
    if(!state.page)return;
    const box=local.gesture?.preview||state.page.characters[state.activeIndex]?.bbox_xyxy;if(!box)return;
    const sx=overlay.width/state.page.image_size[0],sy=overlay.height/state.page.image_size[1], [l,t,r,b]=box;
    context.strokeStyle='#176b62';context.lineWidth=2;context.setLineDash([5,3]);context.strokeRect(l*sx,t*sy,(r-l)*sx,(b-t)*sy);context.setLineDash([]);
    context.fillStyle='#fff';for(const [x,y] of [[l,t],[r,t],[l,b],[r,b]]){context.fillRect(x*sx-4,y*sy-4,8,8);context.strokeRect(x*sx-4,y*sy-4,8,8);}
  }
  function point(event) {const rect=overlay.getBoundingClientRect(),[w,h]=state.page.image_size;return [Math.round(Math.max(0,Math.min(w,(event.clientX-rect.left)*w/rect.width))),Math.round(Math.max(0,Math.min(h,(event.clientY-rect.top)*h/rect.height)))];}
  overlay.addEventListener('pointerdown',event=>{
    if(state.busy||!state.page||event.button!==0)return;
    const start=point(event);let item=null,corner=-1;
    if(mode.value!=='add') {
      const active=state.page.characters[state.activeIndex],rect=overlay.getBoundingClientRect();
      if(active){const [l,t,r,b]=active.bbox_xyxy;corner=[[l,t],[r,t],[l,b],[r,b]].findIndex(([x,y])=>Math.abs(start[0]-x)*rect.width/state.page.image_size[0]<=12&&Math.abs(start[1]-y)*rect.height/state.page.image_size[1]<=12);if(corner>=0)item=active;}
      if(!item)item=state.page.characters.find(row=>{const [l,t,r,b]=row.bbox_xyxy;return start[0]>=l&&start[0]<=r&&start[1]>=t&&start[1]<=b;});
      if(!item)return;
      focusGlyph(item.index);
    }
    local.gesture={start,item,corner,original:item?[...item.bbox_xyxy]:null,preview:item?[...item.bbox_xyxy]:[...start,...start]};
    overlay.setPointerCapture(event.pointerId);event.preventDefault();drawOverlay();
  });
  overlay.addEventListener('pointermove',event=>{
    const gesture=local.gesture;if(!gesture||!state.page)return;const current=point(event),[w,h]=state.page.image_size;
    if(!gesture.item)gesture.preview=[Math.min(gesture.start[0],current[0]),Math.min(gesture.start[1],current[1]),Math.max(gesture.start[0],current[0]),Math.max(gesture.start[1],current[1])];
    else if(gesture.corner>=0){const box=[...gesture.original],right=gesture.corner%2===1,bottom=gesture.corner>=2;box[right?2:0]=Math.max(right?box[0]+4:0,Math.min(right?w:box[2]-4,current[0]));box[bottom?3:1]=Math.max(bottom?box[1]+4:0,Math.min(bottom?h:box[3]-4,current[1]));gesture.preview=box;}
    else {const [l,t,r,b]=gesture.original,dx=Math.max(-l,Math.min(w-r,current[0]-gesture.start[0])),dy=Math.max(-t,Math.min(h-b,current[1]-gesture.start[1]));gesture.preview=[l+dx,t+dy,r+dx,b+dy];}
    drawOverlay();
  });
  overlay.addEventListener('pointerup',event=>{
    const gesture=local.gesture;local.gesture=null;if(overlay.hasPointerCapture(event.pointerId))overlay.releasePointerCapture(event.pointerId);drawOverlay();
    if(!gesture||!state.page||state.busy||!validBox(gesture.preview))return;
    if(gesture.original&&gesture.original.join(',')===gesture.preview.join(','))return;
    const replacement=blank(gesture.preview),items=gesture.item?state.page.characters.map(item=>item===gesture.item?replacement:item):[...state.page.characters,replacement];
    applyEdit(items,[replacement],replacement.edit_id);
  });
  for(const name of ['pointercancel','lostpointercapture'])overlay.addEventListener(name,()=>{local.gesture=null;drawOverlay();});
  document.querySelector('#editBoxes').addEventListener('click',()=>{local.editing=!local.editing;sync();});
  document.querySelector('#readingTools').addEventListener('toggle',event=>{
    if(!event.currentTarget.open&&local.editing){local.editing=false;local.gesture=null;sync();}
  });
  document.querySelector('#deleteBox').addEventListener('click',()=>{const item=state.page?.characters[state.activeIndex];if(item)applyEdit(state.page.characters.filter(row=>row!==item),[],state.page.characters[Math.max(0,item.index-1)]?.edit_id);});
  document.querySelector('#splitBox').addEventListener('click',()=>{
    const item=state.page?.characters[state.activeIndex];if(!item||state.busy)return;
    const [l,t,r,b]=item.bbox_xyxy,vertical=document.querySelector('#splitAxis').value==='x',ratio=Number(document.querySelector('#splitRatio').value)/100;
    const cut=Math.round(vertical?l+(r-l)*ratio:t+(b-t)*ratio);
    const parts=vertical?[blank([l,t,cut,b]),blank([cut,t,r,b])]:[blank([l,t,r,cut]),blank([l,cut,r,b])];
    applyEdit(state.page.characters.flatMap(row=>row===item?parts:[row]),parts,parts[0].edit_id);
  });
  document.querySelector('#mergeBox').addEventListener('click',()=>{
    const item=state.page?.characters[state.activeIndex],next=state.page?.characters[state.activeIndex+1];
    if(!item||!next||state.busy)return;
    if(item.line_index!==next.line_index){message.textContent='只支持合并同一行或同一列中的相邻字框。';return;}
    const a=item.bbox_xyxy,b=next.bbox_xyxy,replacement=blank([Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[2],b[2]),Math.max(a[3],b[3])]);
    applyEdit(state.page.characters.flatMap(row=>row===item?[replacement]:row===next?[]:[row]),[replacement],replacement.edit_id);
  });
  coordinates.addEventListener('submit',event=>{event.preventDefault();const item=state.page?.characters[state.activeIndex];if(!item||state.busy)return;const replacement=blank(['left','top','right','bottom'].map(name=>Number(coordinates.elements[name].value)));applyEdit(state.page.characters.map(row=>row===item?replacement:row),[replacement],replacement.edit_id);});
  document.querySelector('#undoBox').addEventListener('click',()=>{
    if(state.busy||!local.history.length)return;state.page=local.history.pop();local.page=state.page;state.activeIndex=-1;pageMetadata();renderGlyphs();readingEmpty.hidden=state.page.characters.length>0;numberedReading.hidden=!state.page.characters.length;resultDetails.hidden=!state.page.characters.length;
    const settings=state.page.recognition_settings;if(settings){polarityInput.value=settings.polarity;directionInput.value=settings.direction;document.querySelector('#recognitionMode').value=settings.recognition_mode;document.querySelector('#rejectionMode').value=settings.rejection_mode;}
    if(state.page.characters.length)focusGlyph(0);else{candidates.replaceChildren();draw();notifyRecognitionState();}
    message.textContent='已撤销本次字框编辑。';
  });

  async function comparisonView() {
    if(!comparison.open)return;
    const sequence=++local.comparisonSequence,item=state.page?.characters[state.activeIndex],grid=document.querySelector('#comparisonGrid');grid.replaceChildren();
    if(!item||!state.requestImage)return;
    const image=await requestImage();if(sequence!==local.comparisonSequence)return;
    const figure=element('figure'),frame=element('div','','comparison-frame'),crop=document.createElement('canvas'),[l,t,r,b]=item.bbox_xyxy;
    crop.width=r-l;crop.height=b-t;crop.getContext('2d').drawImage(image,l,t,r-l,b-t,0,0,r-l,b-t);frame.append(crop);figure.append(frame,element('figcaption','识别输入裁图'));grid.append(figure);
    for(const [index,candidate] of item.candidates.entries()) {
      const figure=element('figure'),frame=element('div',candidate.character,'comparison-frame comparison-glyph');
      figure.append(frame,element('figcaption','候选 '+(index+1)+' · '+candidate.unicode));grid.append(figure);
    }
    setZoom();
  }
  function setZoom() {const zoom=document.querySelector('#compareZoom').value;document.querySelector('#comparisonGrid').style.setProperty('--compare-zoom',zoom);document.querySelector('#compareZoomValue').value=zoom+'×';}
  let inputImage=null,inputEncoded=null;
  async function requestImage(encoded=state.requestImage) {if(inputEncoded!==encoded){inputEncoded=encoded;inputImage=new Image();inputImage.src='data:image/'+(encoded.startsWith('/9j/')?'jpeg':'png')+';base64,'+encoded;}const image=inputImage;await image.decode();return image;}
  document.querySelector('#compareGlyphs').addEventListener('click',()=>{comparison.open=true;comparisonView().catch(error=>{message.textContent=error.message;});comparison.scrollIntoView({block:'nearest'});});
  comparison.addEventListener('toggle',()=>{if(comparison.open)comparisonView().catch(error=>{message.textContent=error.message;});});
  document.querySelector('#compareZoom').addEventListener('input',setZoom);

  function resetWordResults() {local.wordSequence++;local.wordRequest?.abort();wordResults.replaceChildren();wordStatus.textContent='';}
  function wordSelections(rows) {
    const assistance=new Map((state.readingAssistance||[]).map(row=>[row.index,row]));
    return rows.map(item=>{
      const review=!item.rejected&&!item.inference_pending&&assistance.get(item.index+1);
      const chosen=review&&item.candidates.find(candidate=>candidate.unicode===review.suggested_unicode);
      return {candidate:chosen||item.candidates[0],assisted:Boolean(review)};
    });
  }
  function syncWordResults() {
    const items=state.page?.characters||[],selections=wordSelections(items);
    const identity=items.map((row,index)=>[row.edit_id,row.line_index,row.status,Boolean(row.rejected),
      Boolean(row.inference_pending),selections[index].candidate?.unicode,selections[index].assisted].join('|')).join(';');
    if(local.wordIdentity!==identity){local.wordIdentity=identity;resetWordResults();}
  }
  wordStart.addEventListener('change',resetWordResults);wordEnd.addEventListener('change',resetWordResults);document.querySelector('#wordTrial').addEventListener('change',resetWordResults);
  document.querySelector('#wordLookupForm').addEventListener('submit',async event=>{
    event.preventDefault();if(state.busy||!state.page)return;resetWordResults();
    const start=Number(wordStart.value),end=Number(wordEnd.value),rows=state.page.characters.slice(start,end+1),trial=document.querySelector('#wordTrial').checked;
    if(end<start||rows.length<2||rows.length>20){wordStatus.textContent='请选择连续的2至20个字框。';return;}
    if(rows.some(row=>row.line_index!==rows[0].line_index)){wordStatus.textContent='请选择同一行或同一列的连续字。';return;}
    if(rows.some(row=>row.rejected||row.inference_pending||!row.candidates.length)){wordStatus.textContent='选区含空白、未完成或已否定的候选，不能据此联查。';return;}
    const selections=wordSelections(rows),assisted=selections.some(row=>row.assisted);
    if(!trial&&(assisted||rows.some(row=>row.status==='abstained'))){wordStatus.textContent='选区有待核实字，请勾选“使用待核实候选试查”。';return;}
    const query=selections.map(row=>row.candidate.character).join(''),sequence=local.wordSequence;
    local.wordRequest=new AbortController();wordStatus.textContent='正在查找词典中的完整词语…';
    try {
      const result=await upgradeRequest('/search?q='+encodeURIComponent(query)+'&kind=word',null,{signal:local.wordRequest.signal});
      if(sequence!==local.wordSequence)return;
      const matches=result.results.filter(row=>row.kind==='word'&&row.text===query);
      wordStatus.textContent=(assisted?'AI联读候选试查 · ':trial?'待核实候选试查 · ':'模型首选联查 · ')+(matches.length?'找到 '+matches.length+' 条完整词语记录':'未找到完整词语记录')+'；不是整段翻译。';
      for(const row of matches){const article=element('article','','word-match');article.append(element('strong',row.text,'word-glyph'),element('p',(row.definitions||[]).map(value=>value.text).join('；')||'暂无释义'));for(const source of row.source_records||[])article.append(element('p',sourceDescription(source),'upgrade-note'));const link=element('a','打开字典条目');link.href='/?q='+encodeURIComponent(row.text);article.append(link);wordResults.append(article);}
    } catch(error){if(sequence===local.wordSequence&&error.name!=='AbortError')wordStatus.textContent=error.message;}
  });

  document.querySelector('#exportReading').addEventListener('click',async()=>{
    if(state.busy||local.exporting||!state.page)return;local.exporting=true;sync();message.textContent='正在准备导出…';
    try {
      const format=document.querySelector('#reportFormat').value,input=state.requestImage,record={schema:'xiazi-reading-report-v1',created_at:new Date().toISOString(),file_name:state.source.name,page:{...structuredClone(state.page),text:transcript.value,reading_assistance:structuredClone(state.readingAssistance||[])},requires_manual_verification:true};
      if(format==='json'){downloadWorkbenchFile(new Blob([JSON.stringify(record,null,2)],{type:'application/json'}),'夏字有据-识读数据.json');}
      else {
        const source=await requestImage(input),marked=document.createElement('canvas');marked.width=source.naturalWidth;marked.height=source.naturalHeight;
        const context=marked.getContext('2d');context.drawImage(source,0,0);const scale=Math.max(1,Math.max(marked.width,marked.height)/1200),size=Math.round(18*scale);
        for(const item of record.page.characters){const [l,t,r,b]=item.bbox_xyxy;context.strokeStyle=needsReview(item)?'#ab4a3c':'#176b62';context.lineWidth=2*scale;context.strokeRect(l,t,r-l,b-t);context.font='bold '+size+'px sans-serif';const label=String(item.index+1),width=context.measureText(label).width+8*scale,x=Math.max(0,Math.min(marked.width-width,l)),y=Math.max(0,Math.min(marked.height-size-6*scale,t));context.fillStyle=context.strokeStyle;context.fillRect(x,y,width,size+6*scale);context.fillStyle='#fff';context.textBaseline='top';context.fillText(label,x+4*scale,y+2*scale);}
        if(format==='png'){const blob=await toBlob(marked,'image/png');downloadWorkbenchFile(blob,'夏字有据-编号字框.png');}
        else {
          const fontResponse=await fetch('/assets/NotoSerifTangut-Regular.ttf');if(!fontResponse.ok)throw new Error('字体读取失败，请重试。');
          const fontBlob=await fontResponse.blob();
          const font=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error('字体编码失败。'));reader.readAsDataURL(fontBlob);});
          downloadWorkbenchFile(new Blob([readingReportHTML(record,marked.toDataURL('image/png'),font)],{type:'text/html;charset=utf-8'}),'夏字有据-识读报告.html');
        }
      }
      message.textContent='已导出；候选与词典释义仍需核实。';
    } catch(error){message.textContent='导出失败：'+error.message;}
    finally {local.exporting=false;sync();}
  });

  function sync() {
    const page=state.page,items=page?.characters||[],item=items[state.activeIndex];
    syncWordResults();
    if(page!==local.page||page?.characters!==local.items) {
      if(page!==local.page){local.history.clear();local.gesture=null;}
      local.page=page;local.items=page?.characters;for(const row of items)uid(row);
      resetWordResults();wordStart.replaceChildren(...items.map(row=>new Option(String(row.index+1),row.index)));wordEnd.replaceChildren(...items.map(row=>new Option(String(row.index+1),row.index)));
      wordStart.value=String(Math.max(0,state.activeIndex));wordEnd.value=String(Math.min(items.length-1,Math.max(0,state.activeIndex)+1));
    }
    if(local.input!==state.requestImage){local.input=state.requestImage;inputEncoded=null;inputImage=null;local.history.clear();message.textContent='';}
    if(!page)local.editing=false;
    const tools=document.querySelector('#readingTools');tools.hidden=!page;if(!page)tools.open=false;
    editor.hidden=!local.editing;overlay.hidden=!local.editing||!page;document.querySelector('#editBoxes').setAttribute('aria-pressed',String(local.editing));
    redetect.hidden=!page?.edited_boxes;recognizeButton.title=page?.edited_boxes?'按当前字框重新识别，保留手动调整':'重新自动检测并识别图片';
    for(const control of toolbar.querySelectorAll('button,select,input'))control.disabled=state.busy||!page;
    const task=state.recognitionTask,pending=items.filter(item=>item.inference_pending===true).length;
    retry.hidden=!pending;retry.textContent='重试未完成（'+pending+'）';cancel.hidden=!task;cancel.disabled=!task||task.cancelled;
    operation.hidden=!task;taskActions.hidden=!task&&!pending;
    toolbar.hidden=!page&&!task&&!message.textContent;
    if(task){progressText.textContent=task.cancelled?'正在停止等待…':task.label;if(task.total){progress.max=task.total;progress.value=task.completed;}else progress.removeAttribute('value');}
    document.querySelector('#undoBox').disabled=state.busy||!local.history.length;
    for(const id of ['splitBox','deleteBox'])document.querySelector('#'+id).disabled=state.busy||!item;
    document.querySelector('#mergeBox').disabled=state.busy||!item||!items[state.activeIndex+1]||items[state.activeIndex+1].line_index!==item.line_index;
    document.querySelector('#exportReading').disabled=state.busy||local.exporting||!page;
    for(const control of document.querySelector('#wordLookupForm').elements)control.disabled=state.busy||items.length<2;
    for(const control of document.querySelectorAll('.reading-row,.glyph-result'))control.disabled=state.busy;
    for(const [index,name] of ['left','top','right','bottom'].entries()){coordinates.elements[name].value=item?.bbox_xyxy[index]??'';coordinates.elements[name].disabled=state.busy||!item;}
    coordinates.querySelector('button').disabled=state.busy||!item;
    comparisonView().catch(error=>{message.textContent=error.message;});resizeOverlay();
  }
  new ResizeObserver(resizeOverlay).observe(canvas);
  document.addEventListener('readingassistancechange',syncWordResults);
  document.addEventListener('recognitionstatechange',sync);sync();
}

if(typeof module!=='undefined')module.exports={orderEditedCharacters,readingReportHTML,createPageHistory};
if(typeof document!=='undefined'&&document.querySelector('#recognizePanel'))initWorkbench();
