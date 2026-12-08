<script lang="ts">
 import { untrack } from "svelte";
 import { onMount } from 'svelte';
 import { api, type MailDraft } from './api';
 import type { Texts } from './i18n';
 let { draft, t, blocked = false }: { draft: MailDraft; t: Texts; blocked?: boolean } = $props();
 let current = $state<MailDraft>(untrack(() => draft));
 let busy = $state(false);
 let error = $state(false);
 onMount(() => { api.mail(draft.id).then(v => current = v).catch(() => error = true); });
 // Re-sync pending cards whenever a new turn finishes (a newer draft in the chat supersedes older pending cards).
 $effect(() => {
  if (!blocked && current.state === 'pending') {
   api.mail(draft.id).then(v => current = v).catch(() => {});
  }
 });
 async function act(action: 'send' | 'cancel') {
  busy = true; error = false;
  try { current = await api.mailAction(draft.id, action); }
  catch { error = true; await api.mail(draft.id).then(v => current = v).catch(() => {}); }
  finally { busy = false; }
 }
</script>
<section class="mail-card" aria-label={t.mailConfirm}>
 <strong>{t.mailConfirm}</strong>
 {#if current.unknown_recipient}<p role="note">⚠ {t.mailUnknown}</p>{/if}
 {#if current.external_mail}<p role="note">⚠ {t.mailExternal}</p>{/if}
 <p>{t.mailTo} : {current.destinataire}<br />{t.mailSubject} : {current.objet}</p>
 <p>{t.mailAttachment} : {#if current.attachment}<a href="/api/files/{encodeURIComponent(current.attachment.id)}" target="_blank" rel="noopener noreferrer">{current.attachment.name}</a>{:else}{t.mailNone}{/if}</p>
 <pre>{current.corps}</pre>
 <p role="status">{t.mailStates[current.state as keyof typeof t.mailStates] ?? current.state}</p>
 {#if current.state === 'pending'}
 <button disabled={busy || blocked} onclick={() => act('send')}>{t.send}</button>
 <button disabled={busy || blocked} onclick={() => act('cancel')}>{t.mailCancel}</button>
 {/if}
 {#if error}<p role="alert">{t.mailError}</p>{/if}
</section>
<style>
 .mail-card { border: 1px solid var(--line); border-radius: 1rem; padding: 1rem; margin: .8rem 0; min-width: 0; max-width: 100%; box-sizing: border-box; overflow: hidden; }
 .mail-card p, .mail-card a { overflow-wrap: anywhere; word-break: break-word; }
 pre { white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; font: inherit; max-width: 100%; overflow-x: auto; }
 button { padding: .6rem 1rem; border: 1px solid var(--line); border-radius: .6rem; margin-right: .5rem; margin-top: .35rem; }
</style>
