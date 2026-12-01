// Alfred: olho em canvas. Carrega antes de app.js; usa o objeto global `msgs` (definido em app.js) so depois de iniciar().
// ---- olho retro em canvas: repouso (pontos) e fosforo (ascii) conforme o departamento ativo ----
// Estados: idle (piscada lenta), closing (fechando para abrir a conversa/pedido), closed (fechado na transicao).
// A paleta e o modo vem do CSS (--olho-fg, --olho-modo); o JS nao conhece nomes de departamento.
const olho = (() => {
  const $ = s => document.querySelector(s);
  const el = $('#olho'), cv = $('#olhoCv'), ctx = cv.getContext('2d');
  const reduz = matchMedia('(prefers-reduced-motion: reduce)');
  const RAMPA = ' .:-=+*#%', TAU = Math.PI * 2;
  const S = {estado: 'idle', ativo: false, abertura: 1, tw: null, piscada: null, proxPisc: 0, gx: 0, gy: 0, ax: 0, ay: 0,
    proxOlhar: 0, tela: 'repouso', dept: '', nome: '', st: {}, modo: 'pontos', cor: '#d4d7d4',
    W: 0, H: 0, cols: 0, rows: 0, dpr: 1, ultimo: 0, prom: null, seg: 0};
  const rnd = (a, b) => a + Math.random() * (b - a);
  const suave = p => p < .5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;

  function alvo(para, ms, fim){
    if (reduz.matches || !ms) { S.tw = null; S.abertura = para; if (fim) fim(); return; }
    S.tw = {de: S.abertura, para, t0: performance.now(), dur: ms, fim};
  }
  function agendarPiscada(now){ S.piscada = null; S.proxPisc = now + (S.ativo ? rnd(3000, 5500) : rnd(4200, 7500)); }

  function fechar(){  // chamar antes de revelar o chat; resolve quando as palpebras fecharam
    if (S.estado === 'closing' || S.estado === 'closed') return S.prom || Promise.resolve();
    const esperar = S.tela === 'repouso' && !reduz.matches;
    S.estado = 'closing'; S.espera = esperar; rotulos();
    const p = new Promise(res => {
      let feito = false;
      const fim = () => {
        if (feito) return; feito = true;
        if (S.estado !== 'closing') return res();
        S.estado = 'closed'; rotulos(); res();
        clearTimeout(S.seg); S.seg = setTimeout(() => { if (S.estado === 'closed') abrir(); }, 2500);
      };
      alvo(0, 480, fim);
      setTimeout(fim, 800);  // aba em segundo plano: o requestAnimationFrame pausa
    });
    S.prom = p;
    if (esperar) return p;
    p.then(abrir); return Promise.resolve();  // ja em conversa: piscada rapida, sem atrasar o envio
  }
  function abrir(){
    clearTimeout(S.seg); S.estado = 'idle'; S.prom = null; rotulos(); alvo(1, 700); agendarPiscada(performance.now());
  }

  function paleta(){
    const cs = getComputedStyle(el), modo = cs.getPropertyValue('--olho-modo').trim() === 'ascii' ? 'ascii' : 'pontos';
    const mudou = modo !== S.modo;
    S.modo = modo; S.cor = cs.getPropertyValue('--olho-fg').trim() || '#d4d7d4'; el.dataset.modo = modo;
    resize();
    if (mudou && S.estado === 'idle' && !reduz.matches) S.piscada = performance.now();  // piscada na troca de estilo
  }
  function agente(dept, nome){  // dept = id do departamento ("design"), nome = nome do agente
    dept = (dept || '').toLowerCase(); nome = nome || '';
    const b = document.body.dataset;
    if (dept) b.agentDept = dept; else delete b.agentDept;
    if (nome) b.agentName = nome; else delete b.agentName;
    S.dept = dept; S.nome = nome; paleta(); rotulos();
  }
  function status(a){ S.st = a || {}; S.ativo = !!S.st.ligada; rotulos(); }

  function rotulos(){
    const a = S.st, txt = (n, t) => { if (n.textContent !== t) n.textContent = t; };
    txt($('#oId'), ['Alfred', S.dept, S.nome].filter(Boolean).join(' / '));
    const e = S.estado === 'closing' ? 'fechando' : S.estado === 'closed' ? 'fechado' : a.ligada ? 'ativo' : S.tela === 'repouso' ? 'repouso' : 'em espera';
    txt($('#oEst'), e); el.dataset.estado = S.estado;
    txt($('#oL1'), 'departamento: ' + (S.dept || 'geral'));
    txt($('#oL2'), 'agente: ' + (S.nome || 'alfred') + (a.passo ? ' (' + a.passo.toLowerCase() + ')' : ''));
    txt($('#oL3'), a.pend ? 'aguardando sua decisão' : a.reconectando ? 'reconectando' : a.net ? 'internet: ' + a.net
      : a.ferr ? 'ferramenta: ' + a.ferr : a.ligada ? 'pensando' : S.tela === 'repouso' ? 'em repouso' : 'pronto');
  }

  function resize(){
    const W = cv.clientWidth, H = cv.clientHeight; if (!W || !H) return;
    S.dpr = Math.min(2, window.devicePixelRatio || 1); S.W = W; S.H = H;
    cv.width = Math.round(W * S.dpr); cv.height = Math.round(H * S.dpr);
    S.cols = Math.max(48, Math.min(132, Math.round(W / 4.2)));
    const ca = S.modo === 'ascii' ? 1.7 : 1;
    S.rows = Math.max(8, Math.floor(H / (W / S.cols * ca)));
  }

  const ss = (a, b, x) => { const t = Math.max(0, Math.min(1, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
  function brilho(u, v, K){
    const a = .9, L = 1 - (u / a) * (u / a); if (L <= 0) return 0;
    const f = Math.pow(L, .75), sag = .05 * (1 - K.o) * f;
    const top = -.4 * K.o * f + sag, bot = .25 * K.o * f + sag, th = .02 + .008 * (1 - K.o) + .01 * (1 - f);
    let b = 1 - ss(0, th, Math.min(Math.abs(v - top), Math.abs(v - bot)));  // traco fino, borda suave
    if (v > top && v < bot) {
      const dx = u - K.cx, dy = v - K.cy, r = Math.hypot(dx, dy), q = Math.max(0, (r - K.rp) / (K.ri - K.rp));
      const ang = Math.atan2(dy, dx);
      const fibra = .07 * Math.sin(ang * 30) * Math.sin(ang * 7 + 1.3) * ss(0, .3, q);
      const iris = .16 + .5 * Math.pow(Math.min(1, q), .85) + fibra + .28 * Math.exp(-Math.pow((r - K.ri + .022) / .024, 2));
      const esclera = .07 + .05 * (1 - Math.abs(u) / a);
      let c = esclera + (iris - esclera) * (1 - ss(K.ri - .03, K.ri + .008, r));
      c *= ss(K.rp - .018, K.rp + .03, r);                                        // pupila escura, borda suave
      c += Math.exp(-Math.pow(Math.hypot(u - (K.cx - .085), v - (K.cy - .085)) / .028, 2));  // brilho especular
      c *= .3 + .7 * ss(0, .2, v - top);                                           // sombra gradual da palpebra
      c *= .75 + .25 * ss(0, .12, bot - v);
      b = Math.max(b, Math.min(1, c));
    }
    const vc = top - .07 - .04 * K.o * f;                                          // vinco da palpebra
    b = Math.max(b, (.16 + .4 * K.o) * (1 - ss(0, .014, Math.abs(v - vc))));
    return b;
  }

  function desenhar(now){
    const {W, H, cols, rows} = S, cw = W / cols, ch = H / rows, asp = H / W, K = {};
    let s = 0;
    if (S.piscada !== null) { const p = (now - S.piscada) / 1100; if (p >= 1) agendarPiscada(now); else s = suave(Math.min(1, Math.sin(Math.PI * p) * 1.2)); }
    K.o = Math.max(0, S.abertura * (1 - s));
    K.cx = S.gx * .22; K.cy = S.gy * .08; K.ri = .27; K.rp = K.ri * (.40 + .10 * (S.ativo ? .5 + .5 * Math.sin(now / 900) : 0));
    ctx.setTransform(S.dpr, 0, 0, S.dpr, 0, 0); ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = S.cor;
    const ascii = S.modo === 'ascii', ALFA = [.3, .5, .75, 1], cam = [[], [], [], []];
    if (ascii) { ctx.font = Math.round(ch * .88) + 'px ui-monospace,Menlo,Consolas,monospace'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; }
    for (let j = 0; j < rows; j++) {
      const v = ((j + .5) / rows - .5) * 2 * asp, y = (j + .5) * ch;
      for (let i = 0; i < cols; i++) {
        const b = brilho(((i + .5) / cols) * 2 - 1, v, K); if (b < .06) continue;
        cam[Math.min(3, Math.floor(b * 4))].push((i + .5) * cw, y, b);
      }
    }
    for (let n = 0; n < 4; n++) {
      const l = cam[n]; if (!l.length) continue;
      ctx.globalAlpha = ALFA[n];
      if (ascii) { for (let k = 0; k < l.length; k += 3) ctx.fillText(RAMPA[Math.min(RAMPA.length - 1, Math.floor(l[k + 2] * RAMPA.length))], l[k], l[k + 1]); }
      else { ctx.beginPath(); for (let k = 0; k < l.length; k += 3) { const r = cw * (.13 + .32 * l[k + 2]); ctx.moveTo(l[k] + r, l[k + 1]); ctx.arc(l[k], l[k + 1], r, 0, TAU); } ctx.fill(); }
    }
    ctx.globalAlpha = 1;
  }

  function quadro(now){
    requestAnimationFrame(quadro);
    if (document.hidden || !el.offsetParent || now - S.ultimo < 40) return;
    const dt = now - S.ultimo; S.ultimo = now;
    if (!S.W) resize(); if (!S.W) return;
    if (S.tw) {
      const p = Math.min(1, (now - S.tw.t0) / S.tw.dur); S.abertura = S.tw.de + (S.tw.para - S.tw.de) * suave(p);
      if (p >= 1) { const f = S.tw.fim; S.tw = null; if (f) f(); }
    }
    if (!reduz.matches) {
      if (S.estado === 'idle' && S.piscada === null && now >= S.proxPisc) S.piscada = now;
      if (now >= S.proxOlhar) { S.ax = rnd(-1, 1); S.ay = rnd(-.5, .5); S.proxOlhar = now + (S.ativo ? rnd(700, 1800) : rnd(1600, 3800)); }
      const k = 1 - Math.exp(-Math.min(dt, 100) / 180); S.gx += (S.ax - S.gx) * k; S.gy += (S.ay - S.gy) * k;
    }
    desenhar(now);
  }

  function tela(repouso){
    S.tela = repouso ? 'repouso' : 'conversa'; el.dataset.tela = S.tela;
    if (repouso) agente('', '');
    if (S.estado !== 'idle') abrir();
    rotulos();
  }
  function iniciar(){
    new MutationObserver(() => {
      const r = !!$('#empty');
      if ((S.tela === 'repouso') !== r) tela(r); else if (r && S.estado === 'closed') abrir();
    }).observe(msgs, {childList: true});
    new ResizeObserver(resize).observe(cv);
    S.tela = $('#empty') ? 'repouso' : 'conversa'; el.dataset.tela = S.tela;
    paleta(); rotulos(); agendarPiscada(performance.now()); requestAnimationFrame(quadro);
  }
  return {iniciar, fechar, abrir, agente, status, paleta, ocupado: () => S.estado === 'closing' && S.espera, estado: () => S.estado};
})();
