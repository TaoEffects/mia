import assert from 'node:assert/strict';
import { test } from 'node:test';
import { api, type MailDraft } from '../src/lib/api.ts';
import { emptyState, send, showsDots, type Server } from '../src/lib/conversation.ts';
const draft: MailDraft = { id: 'draft', state: 'pending', destinataire: 'client@example.org', objet: 'Objet', corps: 'Bonjour,\nTexte\nSignature', attachment: null, unknown_recipient: true, external_mail: true };

test('mail draft event displays exact content, warnings and removes waiting dots', async () => {
 const s=emptyState(); s.draft='prépare';
 const server: Server={
  async createChat(){return {id:'c',title:'',updated_at:0};},
  async openChat(){throw new Error('unexpected');},
  async sendMessage(_id,_content,_parent,_options,event){
   event({type:'start',user_message_id:'q',assistant_message_id:'a'});
   event({type:'mails',items:[draft]});
   assert.deepEqual(s.shown[1].mails,[draft]);
   assert.equal(showsDots(s,s.shown[1]),false);
   event({type:'done',message_id:'a'});
  }
 };
 await send(s,server,{},()=>{});
 assert.equal(s.shown[1].mails?.[0].corps,draft.corps);
});

test('mail click sends only the draft id with CSRF header; settings send password once', async () => {
 const original=globalThis.fetch;
 const calls: {url: string; options: RequestInit}[]=[];
 globalThis.fetch=async (url,options) => {calls.push({url:String(url),options:options!}); return new Response(JSON.stringify(draft),{status:200});};
 try {
  await api.mailAction('draft/id','send');
  assert.equal(calls[0].url,'/api/mails/draft%2Fid/send');
  assert.equal(calls[0].options.method,'POST');
  assert.equal((calls[0].options.headers as Record<string,string>)['X-Mia'],'1');
  assert.equal(calls[0].options.body,undefined);
  await api.saveMailSettings({mot_de_passe:'fake-secret'});
  assert.equal(calls[1].url,'/api/settings/mail');
  assert.equal(JSON.parse(calls[1].options.body as string).mot_de_passe,'fake-secret');
 } finally {globalThis.fetch=original;}
});
