// Alfred: aplicacao (SSE, conversa, /menu, modulos, conexoes, aprovacoes e notificacoes). Depende de olho.js, carregado antes.
const $ = s => document.querySelector(s);
const ICON_SEND = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg>';
const ICON_STOP = '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>';

let token = localStorage.getItem('alfred_token') || '';
let nome = '';
let ctrl = null; // AbortController da resposta em andamento

// ---- senha: vem no link (#t=...) ou é digitada ----
(function lerHash(){
  const m = location.hash.match(/t=([^&]+)/);
  if (m) {
    token = decodeURIComponent(m[1]);
    try { localStorage.setItem('alfred_token', token); } catch(e){}
    history.replaceState(null, '', location.pathname);
  }
})();

function pedirSenha(){ $('#auth').hidden = false; $('#authInp').focus(); }
$('#authForm').addEventListener('submit', e => {
  e.preventDefault();
  token = $('#authInp').value.trim();
  try { localStorage.setItem('alfred_token', token); } catch(e){}
  $('#auth').hidden = true;
  iniciar();
});

async function api(path, opts = {}) {
  const r = await fetch(path, {
    ...opts,
    headers: {'Content-Type':'application/json', 'Authorization':'Bearer ' + token, ...(opts.headers || {})},
  });
  if (r.status === 401) { pedirSenha(); throw new Error('Senha inválida.'); }
  return r;
}

// ---- texto: escapa tudo e renderiza só o básico (código, negrito, crase) ----
const esc = s => s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const inline = s => esc(s)
  .replace(/`([^`\n]+)`/g, '<code>$1</code>')
  .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
  .replace(/\n/g, '<br>');
function md(src){
  return src.split('```').map((p, i) => i % 2
    ? '<pre class="code"><code>' + esc(p.replace(/^[a-zA-Z0-9_+-]*\n/, '')) + '</code></pre>'
    : inline(p)).join('');
}

// ---- mensagens ----
const msgs = $('#msgs');
function perto(){ return msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 140; }
function rolar(){ msgs.scrollTop = msgs.scrollHeight; }
function esconderVazio(){ const e = $('#empty'); if (e) e.remove(); }
function nova(cls){ esconderVazio(); const d = document.createElement('div'); d.className = 'msg ' + cls; msgs.appendChild(d); return d; }


function addUser(t){ const d = nova('user'); d.textContent = t; rolar(); }
function addBot(t){ const d = nova('bot'); d.innerHTML = md(t); rolar(); return d; }
function addSys(t){ const d = nova('sys'); d.textContent = t; rolar(); }
function addCard(titulo, texto){
  const d = nova('card');
  const b = document.createElement('b'); b.textContent = titulo;
  const p = document.createElement('pre'); p.textContent = texto;
  d.append(b, p); rolar();
}

// ---- conversa ----
function setBusy(on){
  $('#send').innerHTML = on ? ICON_STOP : ICON_SEND;
  $('#send').setAttribute('aria-label', on ? 'Parar' : 'Enviar');
  $('#send').dataset.busy = on ? '1' : '';
}

// ---- faixa de atividade (o que o Alfred está fazendo agora) ----
const TITULO0 = document.title;
const atv = {ligada: false, inicio: 0, agente: '', passo: '', ferr: '', net: '', modelo: '', reconectando: false};
let pendentesN = 0, relogioAtv = null;
function renderAtiv(){
  olho.status({ligada: atv.ligada, agente: atv.agente, passo: atv.passo, ferr: atv.ferr, net: atv.net, pend: pendentesN, reconectando: atv.reconectando});
  const el = $('#ativ');
  if (!atv.ligada) { el.hidden = true; return; }
  el.hidden = false; el.innerHTML = '';
  el.appendChild(mk('span', 'pulso'));
  const ch = (t, dest) => el.appendChild(mk('span', 'ch' + (dest ? ' dest' : ''), t));
  if (pendentesN) ch('Aguardando sua decisão' + (pendentesN > 1 ? ' (' + pendentesN + ')' : ''), true);
  if (atv.reconectando) ch('Reconectando...', true);
  if (atv.agente) ch('Agente: ' + atv.agente);
  if (atv.passo) ch(atv.passo);
  if (atv.net) ch('Internet: ' + atv.net);
  if (atv.ferr) ch('Ferramenta: ' + atv.ferr);
  if (atv.modelo) ch('Modelo: ' + atv.modelo);
  if (!el.querySelector('.ch')) ch('Pensando...');
  ch(Math.max(0, Math.round((Date.now() - atv.inicio) / 1000)) + ' s');
}
function atvIniciar(){
  Object.assign(atv, {ligada: true, inicio: Date.now(), agente: '', passo: '', ferr: '', net: '', modelo: '', reconectando: false});
  olho.agente('', '');
  clearInterval(relogioAtv); relogioAtv = setInterval(renderAtiv, 1000); renderAtiv();
}
function atvParar(){ atv.ligada = false; clearInterval(relogioAtv); olho.agente('', ''); renderAtiv(); }
function atualizarPendentes(delta){
  pendentesN = Math.max(0, pendentesN + delta);
  document.title = (pendentesN ? '(!) ' : '') + TITULO0;
  if (!pendentesN) $('#chatBadge').textContent = '';
  renderAtiv();
}

// ---- notificações locais (Service Worker) quando chega um pedido de decisão com a aba oculta ----
// Não é push de servidor: a própria página (que segue ouvindo o SSE) mostra a notificação pelo Service Worker.
// Precisa de https ou localhost (regra do navegador). A permissão só é pedida num clique do usuário (#btnNotif).
const notif = (() => {
  const CHAVE = 'alfred_notif', VISTOS = 'alfred_notif_vistos';
  let reg = null;
  const suportado = () => window.isSecureContext && 'serviceWorker' in navigator && 'Notification' in window;
  const querLigado = () => { try { return localStorage.getItem(CHAVE) === '1'; } catch (e) { return false; } };
  const ativa = () => suportado() && querLigado() && Notification.permission === 'granted';
  const lerVistos = () => { try { return JSON.parse(sessionStorage.getItem(VISTOS) || '[]'); } catch (e) { return []; } };
  const marcarVisto = id => { try { sessionStorage.setItem(VISTOS, JSON.stringify([...lerVistos(), id].slice(-50))); } catch (e) { /* sem storage: só a tag evita repetir */ } };
  async function registro(){
    if (!reg) { await navigator.serviceWorker.register('/sw.js'); reg = await navigator.serviceWorker.ready; }
    return reg;
  }
  async function ligar(){  // chamar SÓ de um clique
    if (!suportado()) return 'insuportado';
    if (Notification.permission === 'default') await Notification.requestPermission();
    if (Notification.permission !== 'granted') return 'negado';
    await registro();
    try { localStorage.setItem(CHAVE, '1'); } catch (e) { /* ok */ }
    return 'ok';
  }
  function desligar(){ try { localStorage.setItem(CHAVE, '0'); } catch (e) { /* ok */ } fecharTodas(); }
  async function avisar(id, titulo, corpo){  // não repete o mesmo pedido (id) ao reatar o SSE ou recarregar
    if (!document.hidden || !ativa() || lerVistos().includes(id)) return;
    marcarVisto(id);
    try {
      (await registro()).showNotification('Alfred aguarda sua decisão', {
        body: titulo + (corpo ? ' - ' + corpo : ''), tag: 'alfred-' + id, renotify: false,
        requireInteraction: true, vibrate: [200, 100, 200], data: {id},
      });
    } catch (e) { /* o "(!)" no título continua avisando */ }
  }
  async function fechar(id){
    if (!reg) return;
    try { (await reg.getNotifications({tag: 'alfred-' + id})).forEach(n => n.close()); } catch (e) { /* ok */ }
  }
  async function fecharTodas(){
    if (!reg) return;
    try { (await reg.getNotifications()).filter(n => (n.tag || '').startsWith('alfred-')).forEach(n => n.close()); } catch (e) { /* ok */ }
  }
  async function iniciar(){  // sem pedir permissão: só reata se o usuário já tinha ligado
    if (ativa()) { try { await registro(); } catch (e) { /* ok */ } }
    atualizarBotao();
  }
  function atualizarBotao(){
    const b = $('#btnNotif');
    if (!suportado()) { b.textContent = 'Avisos indisponíveis'; b.disabled = true; b.title = 'O navegador só permite notificações em https ou localhost.'; return; }
    b.disabled = false;
    b.textContent = ativa() ? 'Avisos ligados' : (Notification.permission === 'denied' ? 'Avisos bloqueados' : 'Ativar avisos');
    b.classList.toggle('on', ativa());
  }
  return {ligar, desligar, avisar, fechar, fecharTodas, iniciar, atualizarBotao, ativa};
})();
$('#btnNotif').addEventListener('click', async () => {
  const t = $('#toast');
  const dizer = m => { t.textContent = m; t.classList.add('show'); setTimeout(() => t.classList.remove('show'), 5000); };
  if (notif.ativa()) { notif.desligar(); notif.atualizarBotao(); return dizer('Avisos desligados.'); }
  const r = await notif.ligar(); notif.atualizarBotao();
  dizer(r === 'ok' ? 'Avisos ligados: você será notificado quando o Alfred precisar de uma decisão e a aba estiver oculta.'
        : r === 'negado' ? 'Permissão negada. Libere as notificações nas configurações do navegador para este site.'
        : 'Este navegador só permite notificações em https ou localhost.');
});
document.addEventListener('visibilitychange', () => { if (!document.hidden) notif.fecharTodas(); });
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', e => {  // clique na notificação: vai direto ao cartão
    if (!e.data || e.data.tipo !== 'foco') return;
    mostrarAba('chat');
    if (/^[0-9a-f]{6,12}$/.test(e.data.id || '')) { const c = document.querySelector('[data-pedido="' + e.data.id + '"]'); if (c) c.scrollIntoView({block: 'center'}); }
  });
}
notif.iniciar();
olho.iniciar();

// ---- cartões de decisão (aprovação de código e permissão de site), atualizados em tempo real pelo servidor ----
const cartoes = new Map();  // id do pedido -> função que aplica o resultado vindo do servidor
function cartaoDecisao(d, cfg){
  const card = mk('div', 'perm'); card.dataset.pedido = d.id;
  card.appendChild(mk('b', null, cfg.titulo));
  cfg.corpo(card);
  const btns = mk('div', 'btns'), tempo = mk('div', 'tempo'), todos = [];
  let resto = d.tempo || 0, fim = false, rel = null;
  function encerrar(msg){
    if (fim) return;
    fim = true; clearInterval(rel); todos.forEach(b => b.disabled = true); tempo.textContent = msg;
    cartoes.delete(d.id); if (!d.decidido) atualizarPendentes(-1);
    notif.fechar(d.id);
  }
  const aplicar = res => encerrar(cfg.resultado[res] || ('Decisão: ' + res));
  for (const [rot, valor, cls] of cfg.opcoes) {
    const b = mk('button', cls, rot); b.type = 'button'; todos.push(b);
    b.onclick = async () => {
      if (fim) return;
      todos.forEach(x => x.disabled = true); tempo.textContent = 'Enviando decisão...';
      try {
        const r = await api(cfg.rota, {method:'POST', body: JSON.stringify(cfg.envio(d.id, valor))});
        if (!r.ok) encerrar('Esse pedido já expirou.');
        else setTimeout(() => aplicar(cfg.local(valor)), 4000);  // o servidor confirma antes disso; isto é só reserva
      } catch (e) { todos.forEach(x => x.disabled = false); tempo.textContent = 'Erro: ' + e.message; }
    };
    btns.appendChild(b);
  }
  card.append(btns, tempo);
  if (d.decidido) { aplicar(d.decidido); return card; }
  atualizarPendentes(1); cartoes.set(d.id, aplicar);
  notif.avisar(d.id, cfg.titulo, cfg.resumo);
  const texto = () => 'O Alfred aguarda sua decisão (' + resto + ' s).';
  tempo.textContent = texto();
  rel = setInterval(() => { resto -= 1; if (resto <= 0) aplicar('expirou'); else tempo.textContent = texto(); }, 1000);
  if ($('#viewChat').hidden) {
    $('#chatBadge').textContent = '(decisão)';
    const t = $('#toast'); t.textContent = cfg.aviso; t.classList.add('show'); setTimeout(() => t.classList.remove('show'), 6000);
  }
  return card;
}
function cartaoAprovacao(d){
  return cartaoDecisao(d, {
    titulo: 'Aprovação necessária', aviso: 'O Alfred pediu sua aprovação', resumo: 'toque para revisar o código antes de executar',
    corpo: card => { card.appendChild(mk('p', null, d.titulo + '. Confira o código antes de liberar:')); card.appendChild(mk('pre', 'cod', d.detalhe)); },
    opcoes: [['Executar', true, 'main'], ['Negar', false, 'neg']],
    rota: '/api/aprovacao/decidir', envio: (id, v) => ({id, aprovado: v}), local: v => v ? 'aprovado' : 'negado',
    resultado: {aprovado: 'Aprovado: executando.', negado: 'Negado: nada foi executado.', expirou: 'Tempo esgotado: nada foi executado.'},
  });
}
function cartaoPermissao(d){
  return cartaoDecisao(d, {
    titulo: 'Pedido de acesso a um site', resumo: d.host, aviso: 'O Alfred pediu permissão para acessar ' + d.host,
    corpo: card => {
      const p = mk('p'); p.append('O Alfred quer abrir ', mk('strong', null, d.host), '.'); card.appendChild(p);
      card.appendChild(mk('div', 'url', d.url));
      if (d.avisos && d.avisos.length) { const ul = mk('ul'); d.avisos.forEach(a => ul.appendChild(mk('li', null, 'Atenção: ' + a))); card.appendChild(ul); }
    },
    opcoes: [['Permitir sempre', 'sempre', 'main'], ['Só desta vez', 'uma_vez', ''], ['Negar', 'negar', 'neg'], ['Negar e bloquear', 'bloquear', 'neg']],
    rota: '/api/internet/decidir', envio: (id, v) => ({id, decisao: v}), local: v => v,
    resultado: {sempre: 'Permitido para sempre.', uma_vez: 'Permitido só desta vez.', negar: 'Negado.', bloquear: 'Negado e bloqueado.',
                expirou: 'Tempo esgotado: o acesso foi negado.'},
  });
}

// ---- resposta em tempo real por SSE (Server-Sent Events) ----
let turnoAtual = null;
const espera = ms => new Promise(r => setTimeout(r, ms));

async function* lerSSE(resp){
  const reader = resp.body.getReader(), dec = new TextDecoder();
  let buf = '';
  for (;;) {
    const {value, done} = await reader.read();
    if (done) return;
    buf += dec.decode(value, {stream: true}).replace(/\r\n/g, '\n');
    let i;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const quadro = buf.slice(0, i); buf = buf.slice(i + 2);
      let id = null, tipo = 'message', dados = [];
      for (const l of quadro.split('\n')) {
        if (l.startsWith('id:')) id = parseInt(l.slice(3).trim(), 10);
        else if (l.startsWith('event:')) tipo = l.slice(6).trim();
        else if (l.startsWith('data:')) dados.push(l.slice(5).replace(/^ /, ''));
      }
      if (dados.length) yield {id, tipo, dado: JSON.parse(dados.join('\n'))};
    }
  }
}

async function acompanhar(turno){
  turnoAtual = turno;
  const bolha = nova('bot');
  bolha.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
  rolar();
  let seg = null, acumulado = '', primeiro = true, fontes = [], netChip = null, ultFerr = null, total = 0;
  const limparTyping = () => { if (primeiro) { bolha.innerHTML = ''; primeiro = false; } };
  const chip = (txt, cls) => { limparTyping(); const c = mk('div', 'tool' + (cls ? ' ' + cls : ''), txt); bolha.appendChild(c); seg = null; return c; };

  function tratar(tipo, d){
    if (tipo === 'texto') {
      limparTyping();
      if (!seg) { seg = mk('div', 'seg'); bolha.appendChild(seg); acumulado = ''; }
      acumulado += d; seg.innerHTML = md(acumulado);
    } else if (tipo === 'agente') {
      limparTyping(); bolha.appendChild(mk('div', 'agente-h', d.nome)); seg = null; atv.agente = d.nome; atv.ferr = ''; atv.net = ''; olho.agente(d.departamento, d.nome);
    } else if (tipo === 'plano') {
      limparTyping(); bolha.appendChild(cartaoPlano(d)); seg = null; total = d.passos.length;
    } else if (tipo === 'status') {
      limparTyping(); bolha.appendChild(mk('div', 'status-l', d)); seg = null;
      const m = /^Passo (\d+) de (\d+)/.exec(d); atv.passo = m ? 'Passo ' + m[1] + ' de ' + m[2] : '';
    } else if (tipo === 'ferramenta') {
      ultFerr = chip('ferramenta: ' + d); atv.ferr = d;
    } else if (tipo === 'atividade') {
      if (d.tipo === 'ferramenta_fim') { atv.ferr = ''; if (ultFerr) ultFerr.textContent += ' (' + d.seg + ' s)'; }
      else if (d.tipo === 'internet') {
        atv.net = d.host + ' - ' + d.texto;
        if (!netChip || !netChip.isConnected) netChip = chip('', 'net');
        netChip.textContent = 'internet: ' + d.host + ' - ' + d.texto + '...';
      }
    } else if (tipo === 'modelo') {
      const mod = (d.provedor ? d.provedor + ' · ' : '') + d.nome + (d.pesado ? ' (pesado)' : ' (leve)'); chip('modelo: ' + mod); atv.modelo = mod;
    } else if (tipo === 'fontes') {
      fontes = d;
    } else if (tipo === 'permissao') {
      limparTyping(); bolha.appendChild(cartaoPermissao(d)); seg = null;
    } else if (tipo === 'aprovacao') {
      limparTyping(); bolha.appendChild(cartaoAprovacao(d)); seg = null;
    } else if (tipo === 'decisao') {
      const f = cartoes.get(d.id); if (f) f(d.resultado);
    } else if (tipo === 'site') {
      atv.net = '';
      const txt = d.ok ? 'site lido: ' + d.host + (d.avisos && d.avisos.length ? ' (com avisos)' : '')
                       : 'site bloqueado: ' + d.host + ' - ' + d.motivo;
      if (netChip && netChip.isConnected) { netChip.textContent = txt; netChip.className = 'tool' + (d.ok ? '' : ' bad'); netChip = null; }
      else chip(txt, d.ok ? '' : 'bad');
    } else if (tipo === 'aviso') {
      addSys(d);
    } else if (tipo === 'cancelado') {
      addSys('Resposta interrompida.'); cartoes.forEach(f => f('expirou'));
    } else if (tipo === 'erro') {
      limparTyping(); addSys('Erro: ' + d);
    }
    renderAtiv();
  }

  let ultimo = 0, terminou = false, falhas = 0;
  while (!terminou) {
    try {
      const r = await api('/api/eventos?turno=' + encodeURIComponent(turno) + '&desde=' + ultimo, {signal: ctrl.signal, headers: {Accept: 'text/event-stream'}});
      if (r.status === 404) throw Object.assign(new Error('A pergunta não está mais no servidor.'), {fatal: true});
      if (!r.ok) throw new Error('Erro ' + r.status);
      atv.reconectando = false;
      for await (const ev of lerSSE(r)) {
        falhas = 0; if (ev.id) ultimo = ev.id;
        const seguir = perto();
        if (ev.tipo === 'fim') { terminou = true; break; }
        tratar(ev.tipo, ev.dado);
        if (seguir) rolar();
      }
    } catch (e) {
      if (e.name === 'AbortError' || e.fatal) { if (e.fatal) addSys('Erro: ' + e.message); break; }
      if (++falhas > 8) { addSys('Perdi a conexão com o Alfred. Recarregue a página: se a resposta terminou, ela estará no histórico.'); break; }
      atv.reconectando = true; renderAtiv();
      await espera(Math.min(1000 * falhas, 5000));
    }
  }
  if (primeiro && bolha.isConnected) bolha.remove();
  else if (fontes.length && bolha.isConnected) bolha.appendChild(mk('div', 'fontes', 'Fontes: ' + fontes.join(' · ')));
  cartoes.forEach(f => f('expirou'));  // pedidos que ficaram abertos não valem mais
}

async function executarTurno(inicio){
  ctrl = new AbortController();
  setBusy(true); atvIniciar();
  try { await inicio(); }
  catch (e) { if (e.name !== 'AbortError') addSys('Erro: ' + e.message); }
  finally {
    turnoAtual = null; ctrl = null; atvParar(); setBusy(false); $('#send').disabled = false; $('#inp').focus();
    api('/api/historico').then(r => r.json()).then(h => { $('#convTitulo').textContent = h.titulo || 'Nova conversa'; }).catch(() => {});
  }
}

function conversar(texto){
  addUser(texto);
  return executarTurno(async () => {
    const r = await api('/api/chat', {method: 'POST', body: JSON.stringify({mensagem: texto}), signal: ctrl.signal});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.erro || ('Erro ' + r.status));
    await acompanhar(j.turno);
  });
}

async function pararResposta(){
  if (!turnoAtual) { if (ctrl) ctrl.abort(); return; }
  $('#send').disabled = true;
  try { await api('/api/cancelar', {method: 'POST', body: JSON.stringify({turno: turnoAtual})}); } catch (e) { /* abaixo */ }
  setTimeout(() => { if (ctrl && turnoAtual) ctrl.abort(); }, 8000);  // se o servidor não confirmar, solta a tela
}

async function retomarTurno(){
  try {
    const j = await (await api('/api/turno/ativo')).json();
    if (j.turno && !ctrl) executarTurno(() => acompanhar(j.turno));
  } catch (e) { /* sem conexão: o aviso de status já aparece */ }
}

async function comando(cmd){
  try {
    if (cmd === '/limpar' && !confirm('Apagar a memória da conversa?')) return;
    const r = await api('/api/comando', {method:'POST', body: JSON.stringify({comando: cmd})});
    const j = await r.json();
    if (!r.ok) throw new Error(j.erro || ('Erro ' + r.status));
    if (cmd === '/limpar') {
      msgs.innerHTML = ''; mostrarVazio(); addSys(j.saida); return;
    }
    if (/^\/(nova|abrir-conversa|modo)(\s|$)/.test(cmd)) { await sincronizar(); addSys(j.saida.split('\n')[0]); return; }
    addCard(cmd, j.saida);
    if (/^\/provedor(\s|$)/.test(cmd)) atualizarStatus();
  } catch (e) { addSys('Erro: ' + e.message); }
}

async function enviar(texto){
  texto = texto.trim();
  if (/^\/menu$/i.test(texto)) { $('#inp').value = ''; ajustar(); paleta.abrir(); return; }
  if (!texto || ctrl || olho.ocupado()) return;
  if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission();
  $('#inp').value = ''; ajustar();
  await olho.fechar();  // palpebras fecham antes de revelar a conversa
  /^\/(equipe|fluxo|trocar-so|importar)(\s|$)/.test(texto) || !texto.startsWith('/') ? conversar(texto) : comando(texto);
}

// ---- paleta /menu: abre com "/" no campo vazio, com "/menu" ou pelo botao ----
const paleta = (() => {
  const el = $('#paleta'), fil = $('#pFiltro'), lista = $('#pLista');
  let itens = [], vis = [], sel = 0;
  const norm = s => s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
  const aberta = () => !el.hidden;

  function filtrar(){
    const ps = norm(fil.value).split(/\s+/).filter(Boolean);
    vis = itens.filter(x => { const t = norm(x.categoria + ' ' + x.rotulo + ' ' + x.desc + ' ' + x.cmd); return ps.every(p => t.includes(p)); });
    sel = Math.max(0, Math.min(sel, vis.length - 1));
  }
  function desenhar(){
    lista.textContent = '';
    if (!vis.length) { const v = document.createElement('div'); v.className = 'p-vazio'; v.textContent = fil.value.trim() ? 'Nenhuma ação encontrada. Enter envia como comando.' : 'Nenhuma ação disponível.'; lista.appendChild(v); return; }
    let cat = null;
    vis.forEach((x, i) => {
      if (x.categoria !== cat) { cat = x.categoria; const c = document.createElement('div'); c.className = 'p-cat'; c.textContent = cat; lista.appendChild(c); }
      const b = document.createElement('button'); b.type = 'button'; b.className = 'p-item' + (i === sel ? ' on' : ''); b.id = 'pi' + i;
      b.setAttribute('role', 'option'); b.setAttribute('aria-selected', i === sel ? 'true' : 'false'); b.tabIndex = -1; b.dataset.i = i;
      const l1 = document.createElement('span'); l1.className = 'p-l1';
      const r = document.createElement('span'); r.className = 'p-rot'; r.textContent = x.rotulo;
      const m = document.createElement('span'); m.className = 'p-cmd'; m.textContent = x.cmd.trim();
      l1.append(r, m); b.appendChild(l1);
      if (x.desc) { const d = document.createElement('span'); d.className = 'p-desc'; d.textContent = x.desc; b.appendChild(d); }
      b.onclick = () => escolher(x);
      lista.appendChild(b);
    });
    fil.setAttribute('aria-activedescendant', 'pi' + sel);
    const on = lista.querySelector('.p-item.on'); if (on) on.scrollIntoView({block: 'nearest'});
  }
  function mover(d){ if (!vis.length) return; sel = (sel + d + vis.length) % vis.length; desenhar(); }
  function escolher(x){
    fechar(false);
    if (x.arg) { inp.value = x.cmd; ajustar(); inp.focus(); } else enviar(x.cmd);
  }
  async function abrir(){
    try { itens = (await (await api('/api/menu')).json()).itens || []; } catch (e) { itens = []; }
    fil.value = ''; sel = 0; filtrar(); desenhar(); el.hidden = false; fil.focus();
  }
  function fechar(foco = true){ el.hidden = true; if (foco) inp.focus(); }

  fil.addEventListener('input', () => { sel = 0; filtrar(); desenhar(); });
  fil.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); mover(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); mover(-1); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      const txt = fil.value.trim();
      if (vis.length) escolher(vis[sel]);
      else if (/^menu$/i.test(txt)) { fil.value = ''; filtrar(); desenhar(); }
      else if (txt) { fechar(false); enviar('/' + txt); }   // nada no catalogo: envia como comando digitado
    }
  });
  el.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); fechar(); } });
  $('#pFechar').onclick = () => fechar();
  $('#btnMenu').onclick = () => (aberta() ? fechar() : abrir());
  return {abrir, fechar, aberta};
})();

// ---- atalhos e sugestões ----
const ATALHOS = [
  ['Sistema', '/sistema'], ['Processos', '/processos'], ['Varrer pasta', '/varrer'],
  ['Duplicados', '/duplicados'], ['Buscar', '/buscar ', true], ['Lembrete', '/lembrete ', true],
  ['Lembretes', '/lembretes'], ['Notas', '/notas'], ['Equipe', '/equipe ', true], ['Agentes', '/agentes'], ['Ajuda', '/ajuda'], ['Limpar memória', '/limpar'],
];
const SUGESTOES = ['Como está meu computador?', 'O que está ocupando mais espaço no disco?', 'Me lembre em 10 minutos de beber água'];

function montarChips(){
  const nav = $('#chips');
  for (const [rotulo, cmd, preencher] of ATALHOS) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = rotulo;
    b.onclick = () => { if (preencher) { $('#inp').value = cmd; $('#inp').focus(); ajustar(); } else enviar(cmd); };
    nav.appendChild(b);
  }
}

function saudacao(){
  const h = new Date().getHours();
  const s = h < 5 ? 'Boa madrugada' : h < 12 ? 'Bom dia' : h < 18 ? 'Boa tarde' : 'Boa noite';
  return nome ? `${s}, ${nome}.` : `${s}.`;
}

function mostrarVazio(){
  const e = document.createElement('div'); e.className = 'empty'; e.id = 'empty';
  e.innerHTML = '<h2></h2><p>Em que posso ajudar?</p><div class="sugs"></div>';
  e.querySelector('h2').textContent = saudacao();
  for (const t of SUGESTOES) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = t;
    b.onclick = () => enviar(t); e.querySelector('.sugs').appendChild(b);
  }
  msgs.appendChild(e);
}

// ---- campo de texto ----
const inp = $('#inp');
function ajustar(){ inp.style.height = 'auto'; inp.style.height = Math.min(inp.scrollHeight, 160) + 'px'; }
inp.addEventListener('input', () => { ajustar(); if (inp.value === '/') { inp.value = ''; ajustar(); paleta.abrir(); } });
inp.addEventListener('keydown', e => {
  const toque = matchMedia('(pointer:coarse)').matches; // no celular, Enter quebra linha
  if (e.key === 'Enter' && !e.shiftKey && !toque) { e.preventDefault(); enviar(inp.value); }
});
$('#form').addEventListener('submit', e => {
  e.preventDefault();
  if (ctrl) pararResposta(); else enviar(inp.value);
});

// ---- lembretes ----
function avisar(texto){
  const t = $('#toast'); t.textContent = 'Lembrete: ' + texto; t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 6000);
  addSys('Lembrete: ' + texto);
  if ('Notification' in window && Notification.permission === 'granted') new Notification('Alfred', {body: texto});
}
async function checarAvisos(){
  if (!token) return;
  try {
    const r = await api('/api/avisos');
    if (r.ok) (await r.json()).avisos.forEach(avisar);
    $('#dot').className = 'dot on';
  } catch (e) { $('#dot').className = 'dot off'; }
}

// ---- abas ----
function mostrarAba(v){
  $('#viewChat').hidden = v !== 'chat'; $('#viewLib').hidden = v !== 'lib'; $('#viewNet').hidden = v !== 'net';
  $('#viewAg').hidden = v !== 'ag'; $('#viewMod').hidden = v !== 'mod'; $('#tabMod').classList.toggle('on', v === 'mod');
  $('#tabChat').classList.toggle('on', v === 'chat'); $('#tabLib').classList.toggle('on', v === 'lib');
  $('#tabNet').classList.toggle('on', v === 'net'); $('#tabAg').classList.toggle('on', v === 'ag');
  const ativa = document.querySelector('.tab.on'); if (ativa && ativa.scrollIntoView) ativa.scrollIntoView({inline: 'nearest', block: 'nearest'});
  if (v === 'ag') carregarAgentes();
  if (v === 'mod') carregarModulos();
  if (v === 'chat') { $('#chatBadge').textContent = ''; inp.focus(); }
  if (v === 'lib') carregarBiblioteca();
  if (v === 'net') carregarInternet();
}
document.querySelectorAll('.tab').forEach(b => b.addEventListener('click', () => mostrarAba(b.dataset.v)));

// ---- biblioteca ----
const fmtBytes = b => b < 1024 ? b + ' B' : b < 1048576 ? (b/1024).toFixed(0) + ' KB' : (b/1048576).toFixed(1) + ' MB';
let maxMB = 50;
const pl = (n, um, varios) => n + ' ' + (n === 1 ? um : varios);

function statusLinha(txt, cls){
  const d = document.createElement('div'); d.className = cls; d.textContent = txt;
  $('#libStatus').appendChild(d); return d;
}

async function carregarBiblioteca(){
  try {
    const j = await (await api('/api/biblioteca')).json();
    maxMB = j.max_mb;
    $('#dropInfo').textContent = 'Até ' + j.max_mb + ' MB por arquivo' +
      (j.pdf ? '' : ' · para PDFs, instale: pip install pypdf');
    $('#libN').textContent = j.resumo.documentos ? '(' + j.resumo.documentos + ')' : '';
    $('#libResumo').textContent = j.resumo.documentos
      ? pl(j.resumo.documentos, 'documento', 'documentos') + ' · ' + pl(j.resumo.trechos, 'trecho', 'trechos') : '';
    const box = $('#docs'); box.innerHTML = '';
    if (!j.documentos.length) {
      const v = document.createElement('div'); v.className = 'vazio-lib';
      v.textContent = 'A biblioteca ainda está vazia.'; box.appendChild(v); return;
    }
    for (const d of j.documentos) {
      const el = document.createElement('div'); el.className = 'doc';
      const bd = document.createElement('div'); bd.className = 'badge'; bd.textContent = d.tipo.slice(0, 4);
      const info = document.createElement('div'); info.className = 'info';
      const nm = document.createElement('div'); nm.className = 'nm'; nm.textContent = d.nome; nm.title = d.nome;
      const mt = document.createElement('div'); mt.className = 'mt';
      mt.textContent = fmtBytes(d.bytes) + ' · ' + pl(d.trechos, 'trecho', 'trechos') + (d.truncado ? ' · cortado (muito longo)' : '');
      info.append(nm, mt);
      const del = document.createElement('button'); del.className = 'del'; del.type = 'button';
      del.textContent = 'Remover'; del.setAttribute('aria-label', 'Remover ' + d.nome);
      del.onclick = async () => {
        if (!confirm('Remover "' + d.nome + '" da biblioteca?')) return;
        await api('/api/biblioteca/remover', {method:'POST', body: JSON.stringify({id: d.id})});
        carregarBiblioteca();
      };
      el.append(bd, info, del); box.appendChild(el);
    }
  } catch (e) { statusLinha('Erro: ' + e.message, 'err'); }
}

async function enviarArquivos(lista){
  $('#libStatus').innerHTML = '';
  for (const f of lista) {
    if (f.size > maxMB * 1048576) { statusLinha(f.name + ': maior que ' + maxMB + ' MB', 'err'); continue; }
    const linha = statusLinha('Lendo ' + f.name + '…', 'work');
    try {
      const r = await api('/api/biblioteca/arquivo', {
        method: 'POST', body: f,
        headers: {'Content-Type': 'application/octet-stream', 'X-Nome': encodeURIComponent(f.name)},
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.erro || ('Erro ' + r.status));
      linha.className = 'ok';
      linha.textContent = j.novo ? 'Pronto: ' + f.name + ' (' + pl(j.documento.trechos, 'trecho', 'trechos') + ' aprendidos)'
                                 : 'Pronto: ' + f.name + ' já estava na biblioteca';
    } catch (e) { linha.className = 'err'; linha.textContent = 'Erro em ' + f.name + ': ' + e.message; }
  }
  carregarBiblioteca();
}

const drop = $('#drop'), fileIn = $('#file');
drop.addEventListener('click', () => fileIn.click());
drop.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileIn.click(); } });
fileIn.addEventListener('change', () => { const l = [...fileIn.files]; fileIn.value = ''; enviarArquivos(l); });
['dragenter','dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave','drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', e => enviarArquivos([...e.dataTransfer.files]));
// soltar um arquivo fora da área não deve abrir/baixar no navegador
window.addEventListener('dragover', e => e.preventDefault());
window.addEventListener('drop', e => e.preventDefault());

$('#colSalvar').addEventListener('click', async () => {
  const texto = $('#colTexto').value.trim(), titulo = $('#colTitulo').value.trim();
  if (!texto) return;
  try {
    const r = await api('/api/biblioteca/texto', {method:'POST', body: JSON.stringify({titulo, texto})});
    const j = await r.json();
    if (!r.ok) throw new Error(j.erro || ('Erro ' + r.status));
    statusLinha('Pronto: ' + j.documento.nome + (j.novo ? ' guardado' : ' já estava na biblioteca'), 'ok');
    $('#colTexto').value = ''; $('#colTitulo').value = '';
    carregarBiblioteca();
  } catch (e) { statusLinha('Erro: ' + e.message, 'err'); }
});

// ---- internet ----
const mk = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };

let netLigada = true;
function linhaSite(host, info, rotulo, aoRemover){
  const el = mk('div', 'doc'), inf = mk('div', 'info');
  const bd = mk('div', 'badge', 'site');
  const nm = mk('div', 'nm', host); nm.title = host;
  inf.append(nm, mk('div', 'mt', info));
  const del = mk('button', 'del', rotulo); del.type = 'button';
  del.setAttribute('aria-label', rotulo + ' ' + host); del.onclick = aoRemover;
  el.append(bd, inf, del); return el;
}
async function carregarInternet(){
  try {
    const j = await (await api('/api/internet')).json();
    netLigada = j.ligada;
    $('#netEstado').textContent = 'Internet do Alfred: ' + (j.ligada ? 'ligada' : 'desligada');
    $('#netSub').textContent = j.ligada ? 'Nenhum site abre sem a sua autorização.' : 'Nada será acessado enquanto estiver desligada.';
    $('#netToggle').textContent = j.ligada ? 'Desligar' : 'Ligar';
    const pr = $('#netProt'); pr.innerHTML = '';
    pr.appendChild(mk('div', null, 'Verificação de reputação (Quad9): ativa'));
    pr.appendChild(mk('div', null, 'Google Safe Browsing: ' + (j.protecoes.safe_browsing ? 'configurado' : 'não configurado (opcional)')));
    pr.appendChild(mk('div', null, 'Exigir reputação verificada: ' + (j.protecoes.reputacao_obrigatoria ? 'sim' : 'não')));
    const lista = (id, itens, vazio, rotulo, chave) => {
      const box = $(id); box.innerHTML = '';
      if (!itens.length) { box.appendChild(mk('div', 'vazio-lib', vazio)); return; }
      for (const e of itens) box.appendChild(linhaSite(e.host, (e.em || '').slice(0, 10) + (e.motivo ? ' - ' + e.motivo : ''), rotulo, async () => {
        await api('/api/internet/remover', {method:'POST', body: JSON.stringify({lista: chave, host: e.host})});
        carregarInternet();
      }));
    };
    lista('#netPerm', j.permitidos, 'Nenhum site autorizado ainda.', 'Revogar', 'permitidos');
    lista('#netBloq', j.bloqueados, 'Nenhum site bloqueado.', 'Desbloquear', 'bloqueados');
    const log = $('#netLog'); log.innerHTML = '';
    if (!j.historico.length) log.appendChild(mk('div', 'vazio-lib', 'Sem atividade ainda.'));
    for (const h of j.historico.slice(0, 15)) {
      const el = mk('div', 'doc'), inf = mk('div', 'info');
      const ok = h.resultado.startsWith('ok'), neg = h.resultado === 'negado';
      const bd = mk('div', 'badge ' + (ok ? 'ok' : neg ? 'mid' : 'bad'), ok ? 'ok' : neg ? 'neg' : 'bloq');
      const nm = mk('div', 'nm', h.host); nm.title = h.url;
      inf.append(nm, mk('div', 'mt', h.em.slice(5, 16).replace('T', ' ') + (h.motivo ? ' - ' + h.motivo : '')));
      el.append(bd, inf); log.appendChild(el);
    }
  } catch (e) { $('#netStatus').appendChild(mk('div', 'err', 'Erro: ' + e.message)); }
}
$('#netToggle').addEventListener('click', async () => {
  await api('/api/internet/ligar', {method:'POST', body: JSON.stringify({ligada: !netLigada})});
  carregarInternet();
});
async function permitirSite(){
  const host = $('#netHost').value.trim();
  if (!host) return;
  const st = $('#netStatus'); st.innerHTML = '';
  try {
    const r = await api('/api/internet/permitir', {method:'POST', body: JSON.stringify({host})});
    const j = await r.json();
    st.appendChild(mk('div', r.ok ? 'ok' : 'err', j.mensagem));
    if (r.ok) $('#netHost').value = '';
    carregarInternet();
  } catch (e) { st.appendChild(mk('div', 'err', 'Erro: ' + e.message)); }
}
$('#netAdd').addEventListener('click', permitirSite);
$('#netHost').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); permitirSite(); } });

// ---- agentes ----
function tagsAgentes(ids){
  const w = mk('div'); ids.forEach(i => w.appendChild(mk('span', 'agtag', '@' + i))); return w;
}
function cartaoPlano(d){
  const c = mk('div', 'plano'); c.appendChild(mk('b', null, d.titulo));
  const ol = mk('ol');
  d.passos.forEach(p => { const li = mk('li'); li.append(mk('strong', null, p.nome), ' - ' + p.tarefa); ol.appendChild(li); });
  c.appendChild(ol); return c;
}
// ---- módulos ----
async function carregarModulos(){
  const box = $('#modLista'), st = $('#modStatus');
  try {
    const lista = (await (await api('/api/modulos')).json()).modulos || [];
    box.innerHTML = '';
    const n = lista.filter(m => m.ativo).length;
    $('#modN').textContent = lista.length ? n + '/' + lista.length : '';
    st.textContent = lista.length ? n + ' de ' + lista.length + ' ativo(s)' : '';
    for (const m of lista) {
      const el = mk('div', 'doc ag' + (m.ativo ? '' : ' off')), inf = mk('div', 'info');
      inf.append(mk('div', 'nm', '[' + m.tag + '] ' + m.nome), mk('div', 'mt', m.descricao || 'sem descrição'),
                 mk('div', 'ferr', (m.guia ? 'manual: ' + m.guia : 'sem manual') + (m.executavel ? ' · executável (com aprovação)' : '')));
      for (const a of m.avisos) inf.appendChild(mk('div', 'ferr', 'aviso: ' + a));
      const tg = mk('button', 'del' + (m.ativo ? ' pri' : ''), m.ativo ? '[x]' : '[ ]'); tg.type = 'button';
      tg.setAttribute('role', 'switch'); tg.setAttribute('aria-checked', m.ativo ? 'true' : 'false');
      tg.setAttribute('aria-label', 'Módulo ' + m.nome); tg.dataset.modulo = m.id;
      tg.onclick = async () => {
        tg.disabled = true;
        try { await api('/api/modulos/' + encodeURIComponent(m.id) + '/toggle', {method:'POST', body: JSON.stringify({ativo: !m.ativo})}); } catch (e) {}
        carregarModulos();
      };
      el.append(inf, tg); box.appendChild(el);
    }
    if (!lista.length) box.appendChild(mk('div', 'vazio-lib', 'Nenhum módulo salvo. Coloque uma pasta em modulos/ (veja modulos/_modelo).'));
  } catch (e) { st.textContent = 'Erro: ' + e.message; }
}
$('#modImpForm').addEventListener('submit', e => {
  e.preventDefault(); const u = $('#modUrl').value.trim(); if (!u) return;
  $('#modUrl').value = ''; mostrarAba('chat'); enviar('/importar ' + u);
});
let agDados = null;
function usarNoChat(texto){ mostrarAba('chat'); inp.value = texto; inp.focus(); ajustar(); }
function renderAgentes(){
  const q = $('#agBusca').value.trim().toLowerCase();
  const box = $('#agDeptos'); box.innerHTML = '';
  for (const d of agDados.departamentos) {
    const ags = d.agentes.filter(a => !q || (a.nome + ' ' + a.descricao + ' ' + a.id).toLowerCase().includes(q));
    if (!ags.length) continue;
    const dep = mk('div', 'depto');
    dep.appendChild(mk('h3', null, d.nome));
    if (d.descricao) dep.appendChild(mk('p', 'dd', d.descricao));
    for (const a of ags) {
      const el = mk('div', 'doc ag' + (a.ativo ? '' : ' off')), inf = mk('div', 'info');
      inf.append(mk('div', 'nm', a.nome), mk('div', 'mt', a.descricao),
                 mk('div', 'ferr', (a.ferramentas.length ? 'ferramentas: ' + a.ferramentas.join(', ') : 'sem ferramentas (só conversa)') + (a.modelo ? ' · modelo: ' + a.modelo : '')));
      const bt = mk('div', 'btns2');
      const us = mk('button', 'del pri', 'Usar'); us.type = 'button'; us.disabled = !a.ativo;
      us.onclick = () => usarNoChat('@' + a.id + ' ');
      const tg = mk('button', 'del', a.ativo ? 'Desligar' : 'Ligar'); tg.type = 'button';
      tg.onclick = async () => { await api('/api/agentes/ativo', {method:'POST', body: JSON.stringify({id: a.id, ativo: !a.ativo})}); carregarAgentes(); };
      bt.append(us, tg); el.append(inf, bt); dep.appendChild(el);
    }
    box.appendChild(dep);
  }
  if (!box.children.length) box.appendChild(mk('div', 'vazio-lib', 'Nenhum especialista encontrado.'));
}
async function carregarAgentes(){
  try {
    agDados = await (await api('/api/agentes')).json();
    $('#agAutoT').textContent = 'Escolha automática: ' + (agDados.auto ? 'ligada' : 'desligada');
    $('#agAutoS').textContent = agDados.auto ? 'O Alfred chama o especialista certo quando o pedido combinar claramente.'
                                              : 'Especialistas só entram quando você chamar.';
    $('#agAuto').textContent = agDados.auto ? 'Desligar' : 'Ligar';
    const fx = $('#agFluxos'); fx.innerHTML = '';
    for (const f of agDados.fluxos) {
      const el = mk('div', 'doc'), inf = mk('div', 'info');
      inf.append(mk('div', 'nm', f.nome), mk('div', 'mt', f.descricao), mk('div', 'ferr', f.passos.map(p => p.nome).join(' > ')));
      const us = mk('button', 'del pri', 'Usar'); us.type = 'button'; us.onclick = () => usarNoChat('/fluxo ' + f.id + ' ');
      el.append(inf, us); fx.appendChild(el);
    }
    if (!agDados.fluxos.length) fx.appendChild(mk('div', 'vazio-lib', 'Nenhum fluxo.'));
    renderAgentes();
    carregarWorkspace();
  } catch (e) { $('#agDeptos').textContent = 'Erro: ' + e.message; }
}
$('#agBusca').addEventListener('input', () => agDados && renderAgentes());
$('#agAuto').addEventListener('click', async () => {
  await api('/api/agentes/auto', {method:'POST', body: JSON.stringify({auto: !agDados.auto})}); carregarAgentes();
});

async function baixarWs(nome, ver){
  const r = await api('/api/workspace/arquivo?nome=' + encodeURIComponent(nome));
  if (!r.ok) throw new Error('Arquivo não encontrado.');
  const txt = await r.text();
  if (ver) return txt;
  const url = URL.createObjectURL(new Blob([txt], {type: 'text/plain;charset=utf-8'}));
  const a = document.createElement('a'); a.href = url; a.download = nome.split('/').pop();
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 2000);
}
async function carregarWorkspace(){
  const box = $('#wsLista'); box.innerHTML = '';
  try {
    const j = await (await api('/api/workspace')).json();
    if (!j.arquivos.length) { box.appendChild(mk('div', 'vazio-lib', 'Nada produzido ainda.')); return; }
    for (const f of j.arquivos) {
      const el = mk('div', 'doc'), inf = mk('div', 'info');
      const ext = (f.nome.split('.').pop() || '').slice(0, 4);
      const nm = mk('div', 'nm', f.nome); nm.title = f.nome;
      inf.append(nm, mk('div', 'mt', fmtBytes(f.tamanho) + ' · ' + new Date(f.em * 1000).toLocaleString('pt-BR')));
      const bt = mk('div', 'btns2');
      const ver = mk('button', 'del pri', 'Ver'); ver.type = 'button';
      ver.onclick = async () => {
        try {
          const t = await baixarWs(f.nome, true);
          const v = $('#wsVisor'); v.innerHTML = '';
          const c = mk('div', 'visor'); c.appendChild(mk('strong', null, f.nome)); c.appendChild(mk('pre', null, t.slice(0, 20000)));
          v.appendChild(c); c.scrollIntoView({behavior: 'smooth', block: 'nearest'});
        } catch (e) { $('#wsStatus').textContent = 'Erro: ' + e.message; }
      };
      const bx = mk('button', 'del', 'Baixar'); bx.type = 'button';
      bx.onclick = () => baixarWs(f.nome, false).catch(e => { $('#wsStatus').textContent = 'Erro: ' + e.message; });
      const rm = mk('button', 'del', 'Apagar'); rm.type = 'button';
      rm.onclick = async () => {
        if (!confirm('Apagar ' + f.nome + ' do workspace?')) return;
        await api('/api/workspace/remover', {method:'POST', body: JSON.stringify({nome: f.nome})}); carregarWorkspace();
      };
      bt.append(ver, bx, rm); el.append(mk('div', 'badge', ext), inf, bt); box.appendChild(el);
    }
  } catch (e) { box.appendChild(mk('div', 'err', 'Erro: ' + e.message)); }
}
$('#nvSalvar').addEventListener('click', async () => {
  const st = $('#nvStatus'); st.innerHTML = '';
  const v = id => $(id).value.trim();
  try {
    const r = await api('/api/agentes/criar', {method:'POST', body: JSON.stringify({
      departamento: v('#nvDepto'), id: v('#nvId'), nome: v('#nvNome'), descricao: v('#nvDesc'),
      palavras: v('#nvPal'), ferramentas: v('#nvFerr'), prompt: v('#nvPrompt')})});
    const j = await r.json();
    st.appendChild(mk('div', r.ok ? 'ok' : 'err', j.mensagem || j.erro));
    if (r.ok) { ['#nvId', '#nvNome', '#nvDesc', '#nvPal', '#nvFerr', '#nvPrompt'].forEach(i => $(i).value = ''); carregarAgentes(); }
  } catch (e) { st.appendChild(mk('div', 'err', 'Erro: ' + e.message)); }
});

// ---- modos e conversas salvas ----
let modos = [], modoAtual = 'geral', filtroConv = 'todas';
const nomeModo = id => (modos.find(m => m.id === id) || {nome: id}).nome;
function rotuloModo(id){ modoAtual = id; $('#btnModo').textContent = nomeModo(id); }
async function carregarModos(){
  const j = await (await api('/api/modos')).json();
  modos = j.modos; rotuloModo(j.atual);
}
function renderHist(h){
  msgs.innerHTML = '';
  if (!h.mensagens.length) { mostrarVazio(); return; }
  for (const m of h.mensagens) {
    if (m.role === 'user') addUser(m.content);
    else { const b = addBot(m.content); if (m.agentes && m.agentes.length) b.insertBefore(tagsAgentes(m.agentes), b.firstChild); }
  }
}
async function sincronizar(){
  const h = await (await api('/api/historico')).json();
  $('#convTitulo').textContent = h.titulo || 'Nova conversa';
  rotuloModo(h.modo);
  renderHist(h);
}
async function trocar(rota, corpo){
  if (ctrl) { addSys('Pare a resposta atual antes de trocar de conversa.'); return false; }
  const r = await api(rota, {method:'POST', body: JSON.stringify(corpo)});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { addSys(j.erro || 'Não foi possível.'); return false; }
  await sincronizar(); return true;
}
$('#btnModo').addEventListener('click', e => {
  e.stopPropagation();
  const m = $('#menuModo');
  if (!m.hidden) { m.hidden = true; return; }
  m.innerHTML = '';
  for (const o of modos) {
    const b = mk('button', o.id === modoAtual ? 'on' : null); b.type = 'button';
    b.append(mk('strong', null, o.nome), mk('small', null, o.descricao));
    b.onclick = async () => {
      m.hidden = true;
      if (ctrl) { addSys('Espere a resposta terminar para trocar o modo.'); return; }
      const r = await api('/api/modo', {method:'POST', body: JSON.stringify({modo: o.id})});
      if (r.ok) { rotuloModo(o.id); addSys('Modo: ' + o.nome + ' - ' + o.descricao); }
    };
    m.appendChild(b);
  }
  m.hidden = false;
});
document.addEventListener('click', e => { if (!e.target.closest('#menuModo')) $('#menuModo').hidden = true; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') { $('#menuModo').hidden = true; $('#painelConv').hidden = true; } });
$('#btnNova').addEventListener('click', () => trocar('/api/conversas/nova', {modo: modoAtual}));
$('#convTitulo').addEventListener('click', async () => {
  const atual = (await (await api('/api/conversas')).json()).atual;
  const t = prompt('Nome da conversa:', $('#convTitulo').textContent);
  if (t && t.trim()) { await api('/api/conversas/renomear', {method:'POST', body: JSON.stringify({id: atual, titulo: t})}); sincronizar(); }
});
const fmtData = iso => { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleString('pt-BR', {day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit'}); };
async function listarConversas(){
  const j = await (await api('/api/conversas')).json();
  const box = $('#listaConv'); box.innerHTML = '';
  const itens = j.conversas.filter(c => filtroConv === 'todas' || c.pendente);
  if (!itens.length) box.appendChild(mk('div', 'vazio-lib', filtroConv === 'todas' ? 'Nenhuma conversa salva ainda.' : 'Nada marcado para depois.'));
  for (const c of itens) {
    const el = mk('div', 'conv' + (c.atual ? ' atual' : ''));
    el.appendChild(mk('div', 't', c.titulo));
    if (c.previa) el.appendChild(mk('div', 'p', c.previa));
    const meta = mk('div', 'm');
    if (c.pendente) meta.appendChild(mk('span', 'tagd', 'para depois'));
    meta.append(nomeModo(c.modo) + ' · ' + pl(c.n, 'mensagem', 'mensagens') + ' · ' + fmtData(c.atualizada));
    el.appendChild(meta);
    const ac = mk('div', 'acoes');
    const abrir = mk('button', 'b2 pri', c.atual ? 'Continuar aqui' : 'Retomar'); abrir.type = 'button';
    abrir.onclick = async () => { if (c.atual || await trocar('/api/conversas/abrir', {id: c.id})) $('#painelConv').hidden = true; };
    const dep = mk('button', 'b2', c.pendente ? 'Tirar de depois' : 'Deixar para depois'); dep.type = 'button';
    dep.onclick = async () => { await api('/api/conversas/marcar', {method:'POST', body: JSON.stringify({id: c.id, pendente: !c.pendente})}); listarConversas(); };
    const ren = mk('button', 'b2', 'Renomear'); ren.type = 'button';
    ren.onclick = async () => {
      const t = prompt('Nome da conversa:', c.titulo);
      if (t && t.trim()) { await api('/api/conversas/renomear', {method:'POST', body: JSON.stringify({id: c.id, titulo: t})}); listarConversas(); if (c.atual) sincronizar(); }
    };
    const del = mk('button', 'b2', 'Apagar'); del.type = 'button';
    del.onclick = async () => {
      if (!confirm('Apagar a conversa "' + c.titulo + '" para sempre?')) return;
      if (await trocar('/api/conversas/apagar', {id: c.id})) listarConversas();
    };
    ac.append(abrir, dep, ren, del); el.appendChild(ac); box.appendChild(el);
  }
}
$('#btnConv').addEventListener('click', () => { $('#painelConv').hidden = false; listarConversas(); });
$('#fechaConv').addEventListener('click', () => { $('#painelConv').hidden = true; });
$('#fTodas').addEventListener('click', () => { filtroConv = 'todas'; $('#fTodas').classList.add('on'); $('#fDepois').classList.remove('on'); listarConversas(); });
$('#fDepois').addEventListener('click', () => { filtroConv = 'depois'; $('#fDepois').classList.add('on'); $('#fTodas').classList.remove('on'); listarConversas(); });

// ---- provedor ativo no cabeçalho: Ollama local como antes; nuvem ganha o rótulo [nuvem] ----
function mostrarStatus(s){
  const sub = $('#sub'), p = s.provedor, nuvem = !!(p && p.nome !== 'ollama');
  sub.textContent = nuvem ? p.rotulo + ' · ' + p.modelo + (s.ferramentas ? ' · com ferramentas' : '')
    : s.modelo + (s.pesado ? ' + ' + s.pesado : '') + (s.ferramentas ? ' · com ferramentas' : '');
  sub.classList.toggle('nuvem', nuvem);
  sub.title = nuvem ? 'Suas mensagens vão para a nuvem. /provedor ollama volta ao modo local.' : '';
}
async function atualizarStatus(){
  try { mostrarStatus(await (await api('/api/status')).json()); } catch (e) {}
}

// ---- início ----
async function iniciar(){
  if (!token) return pedirSenha();
  try {
    const s = await (await api('/api/status')).json();
    nome = s.nome || '';
    mostrarStatus(s);
    $('#dot').className = 'dot on';
    carregarBiblioteca();
    await carregarModos();
    await sincronizar();
    retomarTurno();
  } catch (e) {
    $('#sub').textContent = 'sem conexão com o Alfred'; $('#dot').className = 'dot off';
  }
}

setBusy(false);
montarChips();
$('#saudacao').textContent = saudacao();
for (const t of SUGESTOES) {
  const b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = t;
  b.onclick = () => enviar(t); $('#sugs').appendChild(b);
}
// ---- cor da barra do navegador (theme-color) acompanha o tema: --bg e #050505 no monocromatico e #070c05 no fosforo ----
const temaCor = (() => {
  const meta = document.querySelector('meta[name="theme-color"]');
  function sincronizar(){
    if (!meta) return;
    const c = getComputedStyle(document.body).getPropertyValue('--bg').trim();
    const cor = /^#[0-9a-f]{6}$/i.test(c) ? c.toLowerCase() : '#050505';
    if (meta.getAttribute('content') !== cor) meta.setAttribute('content', cor);
  }
  new MutationObserver(sincronizar).observe(document.body, {attributes: true, attributeFilter: ['data-agent-dept', 'data-phosphor']});
  sincronizar();
  return {sincronizar};
})();

iniciar();
setInterval(checarAvisos, 10000);
