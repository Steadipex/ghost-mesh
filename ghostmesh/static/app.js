'use strict';
const $=id=>document.getElementById(id);
let token='',state=null,selected=null,signature='',busy=false;
function el(tag,text,cls){const x=document.createElement(tag);if(text!==undefined)x.textContent=text;if(cls)x.className=cls;return x;}
async function api(path,body){const options=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-GhostMesh-Token':token},body:JSON.stringify(body)};const response=await fetch(path,options);const data=await response.json();if(!response.ok)throw Error(data.error||response.statusText);return data;}
function notice(text){$('notice').textContent=text;}
function short(id){return id.slice(0,12)+'…';}
function initials(name){return name.trim().split(/\s+/).slice(0,2).map(x=>x.charAt(0)).join('').toUpperCase()||'?';}
function render(){
 const s=state; $('identity').textContent=s.identity.name;$('identity').title=s.identity.id;document.querySelector('.device-avatar').textContent=initials(s.identity.name);
 $('health').textContent='Local node running';$('health').className='pill';$('online').textContent=s.peers.filter(p=>p.online).length;$('count').textContent=s.contacts.length;$('queue').textContent=s.queue;$('contactcount').textContent=s.contacts.length;
 for(const k of ['forwarded','received','syncs','rejected'])$(k).textContent=s.stats[k];
 $('discovery').textContent=`UDP discovery ${s.discovery?'enabled':'disabled'} · Mesh TCP ${s.port}`;
 if(selected&&!s.contacts.some(c=>c.id===selected))selected=null;
 const list=$('contacts');list.replaceChildren();
 const query=$('search').value.trim().toLowerCase();
 const contacts=s.contacts.filter(c=>c.name.toLowerCase().includes(query)||c.id.toLowerCase().includes(query));
 if(!contacts.length)list.append(el('p',s.contacts.length?'No matching contacts.':'No contacts yet. Connect to another device using the Network panel.','note'));
 for(const c of contacts){
  const direct=s.peers.some(p=>p.online&&p.id===c.id);
  const b=el('button',undefined,'contact'+(c.id===selected?' active':''));b.type='button';b.setAttribute('aria-pressed',String(c.id===selected));
  const details=el('span',undefined,'contact-text');details.append(el('strong',c.name),el('small',short(c.id)));
  const dot=el('span','',`dot${direct?' up':''}`);dot.title=direct?'Direct connection available':'No direct connection';
  b.append(el('span',initials(c.name),'avatar'),details,dot);b.title=c.id;
  b.addEventListener('click',()=>{selected=c.id;signature='';render();$('messages').scrollTop=$('messages').scrollHeight;$('message').focus();});list.append(b);
 }
 const peers=$('peers');peers.replaceChildren(); const topo=$('topology');topo.replaceChildren(el('div',s.identity.name+' · YOU','topnode self'));
 if(!s.peers.length)peers.append(el('p','No direct links yet.','note'));
 for(const p of s.peers){const d=el('div',undefined,'peer');const label=el('div');label.append(el('span','',`dot${p.online?' up':''}`),document.createTextNode(p.address));d.append(label,el('small',p.online?'Connected':(p.error||'Waiting for sync')));const rm=el('button','Remove','quiet');rm.type='button';rm.addEventListener('click',async()=>{try{await api('/api/remove',{address:p.address});await refresh();}catch(e){notice(e.message);}});d.append(rm);peers.append(d);if(p.online)topo.append(el('div','↕ '+(s.contacts.find(c=>c.id===p.id)?.name||p.address),'topnode link'));}
 const contact=s.contacts.find(c=>c.id===selected);$('chatname').textContent=contact?contact.name:'Messages';$('chatfp').textContent=contact?contact.id:'Select a contact to start a conversation.';const avatar=document.querySelector('.chat-avatar');if(contact){avatar.textContent=initials(contact.name);}else{avatar.textContent='—';}$('message').disabled=!contact;$('send').disabled=!contact;
 const msgs=s.messages.filter(m=>m.peer===selected);const nextSig=JSON.stringify([selected,msgs]);
 if(signature!==nextSig){signature=nextSig;const area=$('messages');const near=area.scrollHeight-area.scrollTop-area.clientHeight<60;area.replaceChildren();if(!msgs.length){const empty=el('div',undefined,'empty');empty.append(el('strong',contact?'No messages yet':'Your conversations'),el('p',contact?'Send a message to start the conversation.':'Select a contact to view your messages.'));area.append(empty);}
 for(const m of msgs){const b=el('div',m.text,'bubble '+m.direction);const status=m.direction==='out'?` · ${m.status}`:'';b.append(el('small',new Date(m.created*1000).toLocaleString()+status));area.append(b);}if(near)area.scrollTop=area.scrollHeight;}
}
async function refresh(){if(busy)return;busy=true;try{state=await api('/api/state');render();}catch(e){$('health').textContent='Node disconnected';$('health').className='pill offline';}finally{busy=false;}}
$('search').addEventListener('input',()=>{if(state)render();});
$('message').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!$('send').disabled&&$('message').value.trim())$('sendform').requestSubmit();}});
$('peerform').addEventListener('submit',async e=>{e.preventDefault();try{await api('/api/peer',{address:$('address').value.trim()});$('address').value='';notice('Peer added. Waiting for synchronization.');await refresh();}catch(e){notice(e.message);}});
$('sendform').addEventListener('submit',async e=>{e.preventDefault();if(!selected)return;const text=$('message').value;try{await api('/api/send',{recipient:selected,text,ttl:Number($('ttl').value)});$('message').value='';notice('Message saved to the relay queue.');await refresh();}catch(e){notice(e.message);}});
$('copy').addEventListener('click',async()=>{if(!state)return;try{await navigator.clipboard.writeText(state.identity.id);notice('Full fingerprint copied.');}catch(e){notice(state.identity.id);}});
(async()=>{try{token=(await api('/api/session')).token;await refresh();setInterval(refresh,1800);}catch(e){notice('Cannot connect to the local node. Reload after starting GhostMesh.');}})();
