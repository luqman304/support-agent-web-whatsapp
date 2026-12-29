/* Chat widget. Add to any page of the shop: <script src="https://assistant.example.com/widget.js" defer></script>
   Optional: data-lang="fr". Otherwise the language of the page is used. */
(() => {
  const script = document.currentScript, api = new URL(script.src).origin;
  const lang = (script.dataset.lang || document.documentElement.lang || 'en').slice(0, 2) === 'fr' ? 'fr' : 'en';
  const T = {
    en: { open: 'Open chat', close: 'Close chat', title: 'Help', robot: 'Automated assistant', place: 'Write a message', send: 'Send', whatsapp: 'Continue on WhatsApp', source: 'Source', typing: 'Writing…', offline: 'No connection. Trying again…', moved: 'This chat continues on WhatsApp.', fresh: 'Start a new chat', rates: { good: 'Yes', ok: 'Partly', bad: 'No' }, staff: 'Colleague' },
    fr: { open: 'Ouvrir la discussion', close: 'Fermer la discussion', title: 'Aide', robot: 'Assistant automatique', place: 'Écrivez un message', send: 'Envoyer', whatsapp: 'Continuer sur WhatsApp', source: 'Source', typing: 'Écrit…', offline: 'Pas de connexion. Nouvel essai…', moved: 'Cette conversation continue sur WhatsApp.', fresh: 'Nouvelle conversation', rates: { good: 'Oui', ok: 'En partie', bad: 'Non' }, staff: 'Collègue' },
  }[lang];
  const KEY = 'rocaille-chat';
  let token = localStorage.getItem(KEY) || '', last = 0, timer = 0, isOpen = false, welcomed = false, rated = false;

  const host = document.createElement('div');
  const root = host.attachShadow({ mode: 'open' });
  root.innerHTML = `<style>
    :host{all:initial}*{box-sizing:border-box;font:16px/1.45 system-ui,sans-serif}
    .launch{position:fixed;right:18px;bottom:18px;z-index:99999;border:0;border-radius:28px;padding:14px 22px;background:#2f6b4f;color:#fff;cursor:pointer;box-shadow:0 4px 14px #0003}
    .panel{position:fixed;right:18px;bottom:18px;z-index:99999;width:380px;height:min(620px,calc(100vh - 36px));background:#fff;color:#1d2925;border:1px solid #cfd8d3;border-radius:14px;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 8px 30px #0003}
    @media(max-width:480px){.panel{right:0;bottom:0;width:100vw;height:100vh;height:100dvh;border-radius:0;border:0}}
    [hidden]{display:none!important}
    .top{display:flex;align-items:center;gap:10px;background:#2f6b4f;color:#fff;padding:12px 14px}.top b{font-weight:600}.top span{font-size:13px;flex:1}.top button{background:none;border:0;color:#fff;font-size:24px;line-height:1;cursor:pointer;padding:4px 8px}
    .list{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:9px}
    .b{max-width:86%;padding:9px 13px;border-radius:13px;background:#eef3f0;white-space:pre-wrap;overflow-wrap:anywhere}.b.customer{align-self:flex-end;background:#2f6b4f;color:#fff}.b.staff{background:#e4ecfb}
    .b a{display:block;font-size:13px;margin-top:6px;color:#235a41}.b small{display:block;font-size:12px;color:#4d5b54}
    .rates button{font-size:15px;margin:8px 6px 0 0;padding:6px 14px;border:1px solid #2f6b4f;border-radius:16px;background:#fff;color:#235a41;cursor:pointer}
    .ideas{display:flex;flex-direction:column;align-items:flex-end;gap:7px}.ideas button{font-size:15px;padding:8px 14px;border:1px solid #2f6b4f;border-radius:16px;background:#fff;color:#235a41;cursor:pointer;text-align:left}.ideas button:hover{background:#eef3f0}
    .state{padding:0 14px 6px;font-size:13px;color:#4d5b54;min-height:22px}
    form{display:flex;gap:8px;padding:10px;border-top:1px solid #dbe3de}textarea{flex:1;resize:none;height:44px;padding:9px;border:1px solid #9fb0a7;border-radius:8px;color:inherit;background:#fff}form button,.again{border:0;border-radius:8px;background:#2f6b4f;color:#fff;padding:0 16px;cursor:pointer}
    .again{padding:10px 16px;margin:10px}.wa{border:0;background:none;color:#235a41;text-decoration:underline;padding:0 14px 12px;text-align:left;cursor:pointer;font-size:14px}
    button:focus-visible,textarea:focus-visible,a:focus-visible{outline:3px solid #e0a100;outline-offset:2px}
  </style>
  <button class=launch></button>
  <section class=panel role=dialog hidden><div class=top><b></b><span></span><button class=close>×</button></div>
    <div class=list role=log aria-live=polite tabindex=0></div><div class=state role=status></div>
    <button class=again hidden></button><form><textarea rows=1 maxlength=2000></textarea><button></button></form><button class=wa hidden></button></section>`;
  const $ = (q) => root.querySelector(q);
  const list = $('.list'), box = $('textarea'), state = $('.state');
  $('.launch').textContent = T.title; $('.launch').setAttribute('aria-label', T.open);
  $('.panel').setAttribute('aria-label', T.title); $('.top b').textContent = T.title; $('.top span').textContent = T.robot;
  $('.close').setAttribute('aria-label', T.close); box.placeholder = T.place; box.setAttribute('aria-label', T.place);
  $('form button').textContent = T.send; $('.wa').textContent = T.whatsapp; $('.again').textContent = T.fresh;

  const call = async (path, body) => {
    const r = await fetch(api + path, { method: body ? 'POST' : 'GET', headers: { authorization: 'Bearer ' + token, ...(body && { 'content-type': 'application/json' }) }, ...(body && { body: JSON.stringify(body) }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(typeof data.error === 'string' ? data.error : ''), { status: r.status });
    return data;
  };
  // Text is only ever set as text, never as HTML.
  const bubble = (role, text, extra = {}) => {
    const b = document.createElement('div');
    b.className = 'b ' + role;
    if (role === 'staff') b.append(Object.assign(document.createElement('small'), { textContent: T.staff }));
    b.append(text);
    for (const s of extra.sources || []) if (/^https?:/.test(s.url)) b.append(Object.assign(document.createElement('a'), { href: s.url, textContent: `${T.source}: ${s.title}` }));
    if (extra.kind === 'rate' && !rated) {
      const row = document.createElement('div'); row.className = 'rates';
      for (const [score, label] of Object.entries(T.rates)) {
        const k = Object.assign(document.createElement('button'), { textContent: label, type: 'button' });
        k.onclick = async () => { row.remove(); rated = true; try { await call('/api/rating', { score }); } catch { /* not important enough to disturb */ } poll(); };
        row.append(k);
      }
      b.append(row);
    }
    list.append(b); list.scrollTop = list.scrollHeight;
    return b;
  };
  // Questions to click, until the first message.
  const suggest = (texts) => {
    if (!texts.length) return;
    const row = document.createElement('div'); row.className = 'ideas';
    for (const text of texts) { const k = Object.assign(document.createElement('button'), { textContent: text, type: 'button' }); k.onclick = () => send(text); row.append(k); }
    list.append(row);
  };
  const waiting = new Map(); // messages on their way, by id

  const poll = async () => {
    clearTimeout(timer);
    if (!isOpen) return;
    let next = 4000;
    try {
      if (!welcomed) { const h = await call('/api/hello?language=' + lang); bubble('assistant', h.welcome); welcomed = true; if (!token) suggest(h.suggestions || []); }
      if (token) {
        const d = await call('/api/messages?after=' + last);
        rated = d.rated;
        for (const m of d.messages) {
          last = Math.max(last, m.n);
          const mine = m.role === 'customer' && [...waiting].find(([, w]) => w.text === m.text && w.sent);
          if (mine) waiting.delete(mine[0]); else bubble(m.role, m.text, m);
        }
        state.textContent = d.moved ? T.moved : d.typing ? T.typing : '';
        if (d.typing || waiting.size) next = 900;
        $('.wa').hidden = d.moved || d.closed; $('form').hidden = d.moved || d.closed; $('.again').hidden = !(d.moved || d.closed);
      } else state.textContent = '';
    } catch (e) {
      if (e.status === 401 && token) { token = ''; last = 0; localStorage.removeItem(KEY); } else state.textContent = (e.status && e.message) || T.offline;
    }
    timer = setTimeout(poll, next);
  };

  let queue = Promise.resolve();
  const send = (text) => {
    const id = crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(36).slice(2, 12), item = { text, sent: false };
    waiting.set(id, item); $('.ideas')?.remove(); bubble('customer', text);
    queue = queue.then(async () => {
      for (let i = 0; i < 6; i++) {
        try {
          if (!token) { token = (await call('/api/start', { language: lang })).token; localStorage.setItem(KEY, token); }
          item.sent = true;
          await call('/api/messages', { text, id });  // the id makes a repeated attempt harmless
          return poll();
        } catch (e) {
          if (e.status === 401 && token) { token = ''; last = 0; localStorage.removeItem(KEY); continue; }
          if (e.status) { waiting.delete(id); if (e.message) bubble('assistant', e.message); return poll(); }
          state.textContent = T.offline;
          await new Promise((r) => setTimeout(r, 1500 * (i + 1)));
        }
      }
    });
  };
  const show = (open) => { isOpen = open; $('.panel').hidden = !open; $('.launch').hidden = open; if (open) { box.focus(); poll(); } else $('.launch').focus(); };
  $('.launch').onclick = () => show(true);
  $('.close').onclick = () => show(false);
  $('.panel').onkeydown = (e) => { if (e.key === 'Escape') show(false); };
  $('form').onsubmit = (e) => { e.preventDefault(); const t = box.value.trim(); if (t) { box.value = ''; send(t); } };
  box.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('form').requestSubmit(); } };
  $('.again').onclick = () => { token = ''; last = 0; rated = false; waiting.clear(); localStorage.removeItem(KEY); list.replaceChildren(); welcomed = false; $('form').hidden = false; $('.again').hidden = true; poll(); };
  $('.wa').onclick = async () => { const w = window.open('', '_blank'); try { const { url } = await call('/api/whatsapp', {}); if (w) w.location = url; else location.href = url; } catch { if (w) w.close(); state.textContent = T.offline; } };
  // The WhatsApp link needs a chat that has started, so it appears after the first message.
  document.body.append(host);
})();
