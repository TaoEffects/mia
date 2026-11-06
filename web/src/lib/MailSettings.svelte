<script lang="ts">
 import Icon from './Icon.svelte';
 import { untrack } from "svelte";
 import { api, type MailSettings, type Settings } from './api';
 import type { Texts } from './i18n';
 let { value, t, onChange }: {value: MailSettings; t: Texts; onChange: (s: Settings) => void} = $props();
 let address = $state(untrack(() => value.adresse));
 let name = $state(untrack(() => value.nom_expediteur));
 let signature = $state(untrack(() => value.signature));
 let greeting = $state(untrack(() => value.bonjour_auto));
 let copy = $state(untrack(() => value.copie_a_moi));
 let imap = $state(untrack(() => value.serveur_imap));
 let smtp = $state(untrack(() => value.serveur_smtp));
 let password = $state('');
 let busy = $state(false);
 let error = $state(false);
 let saved = $state(false);
 async function save(e: SubmitEvent) {
  e.preventDefault(); busy = true; error = false; saved = false;
  const secret = password; password = '';
  try { onChange(await api.saveMailSettings({adresse: address, nom_expediteur: name, signature, bonjour_auto: greeting, copie_a_moi: copy, serveur_imap: imap, serveur_smtp: smtp, ...(secret ? {mot_de_passe: secret} : {})})); saved = true; }
  catch { error = true; }
  finally { busy = false; }
 }
</script>
<h3>{t.mailBox}</h3>
<form onsubmit={save}>
 <label>{t.mailAddress}<input type="email" required bind:value={address} /></label>
 <label>{t.mailName}<input bind:value={name} /></label>
 <label>{t.mailSignature}<textarea bind:value={signature}></textarea></label>
 <label class="switch"><span>{t.mailGreeting}</span><input type="checkbox" role="switch" bind:checked={greeting} /></label>
 <label class="switch"><span>{t.mailCopy}</span><input type="checkbox" role="switch" bind:checked={copy} /></label>
 <label>{t.mailPreset}<span class="select"><select onchange={e => { const free = e.currentTarget.value === 'free'; imap = free ? 'imap.free.fr' : 'imap.gmail.com'; smtp = free ? 'smtp.free.fr' : 'smtp.gmail.com'; }}><option value="">—</option><option value="gmail">Gmail</option><option value="free">Free</option></select><span class="chevron"><Icon name="chevron" size={1} /></span></span></label>
 <label>imap ssl (993)<input required bind:value={imap} /></label>
 <label>smtp ssl (465)<input required bind:value={smtp} /></label>
 <label>{t.mailPassword}<input type="password" autocomplete="new-password" bind:value={password} /></label>
 <small>{t.mailPasswordHelp} · {value.configure ? t.mailConfigured : t.mailNotConfigured}</small>
 <button disabled={busy}>{t.mailSave}</button>
 {#if error}<p role="alert">{t.saveFailed}</p>{/if}
 {#if saved}<p role="status">{t.mailSaved}</p>{/if}
</form>
<style>
	h3 {
		margin: 1.4rem .3rem .6rem;
		font-size: .78rem;
		font-weight: 500;
		letter-spacing: .06em;
		color: var(--ink-3);
	}
	form {
		padding: .2rem .3rem 0;
	}
	label {
		display: block;
		margin: .85rem 0;
		color: var(--ink-2);
		font-size: .85rem;
	}
	input:not([type=checkbox]), textarea, select {
		display: block;
		width: 100%;
		margin-top: .4rem;
		border-radius: 1rem;
		background: var(--card);
		border: .5px solid var(--line);
		padding: .75rem .9rem;
		font: inherit;
		font-size: 1rem;
		color: var(--ink);
	}
	textarea {
		min-height: 6rem;
		resize: vertical;
	}
	.select {
		display: block;
		position: relative;
	}
	select {
		appearance: none;
		-webkit-appearance: none;
		padding-right: 2.5rem;
	}
	.chevron {
		position: absolute;
		right: .9rem;
		top: 50%;
		transform: translateY(-50%);
		pointer-events: none;
	}
	.switch {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: .8rem;
		padding: .35rem 0;
	}
	.switch input {
		appearance: none;
		-webkit-appearance: none;
		position: relative;
		width: 2.9rem;
		height: 1.75rem;
		margin: 0;
		border: 0;
		border-radius: 1rem;
		background: color-mix(in oklab, var(--ink) 16%, transparent);
		transition: background-color .45s var(--ease);
		cursor: pointer;
		flex: none;
	}
	.switch input::after {
		content: '';
		position: absolute;
		top: .2rem;
		left: .2rem;
		width: 1.35rem;
		height: 1.35rem;
		border-radius: 50%;
		background: #fff;
		box-shadow: 0 2px 6px rgb(0 0 0 / .18);
		transition: transform .45s var(--spring);
	}
	.switch input:checked {
		background: var(--fill);
	}
	.switch input:checked::after {
		transform: translateX(1.15rem);
	}
	small, p {
		color: var(--ink-2);
		font-size: .85rem;
		line-height: 1.45;
	}
	p[role=alert] {
		color: var(--danger);
	}
	button {
		display: block;
		margin-top: 1rem;
		width: 100%;
		height: 3rem;
		border-radius: 1rem;
		background: var(--fill);
		color: var(--on-fill);
	}
</style>
