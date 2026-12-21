// Apresentação do site (20/12/2026, pedido do usuário: "uma apresentação com um site, com motion ... no início deles",
// aberta "toda vez que o app abrir"). Os textos já estão no index.html; aqui só entra o movimento e o "Entrar", que
// chama `seguir` (o iniciar() de app.js) e leva à tela de sempre.
// Motion só com CSS + Web Animations API. Com prefers-reduced-motion, tudo aparece parado, no estado final.
// Segurança: nenhum innerHTML — o texto existente é dividido em <span> por textContent.
"use strict";

// a memória do prazo do exemplo, como o domínio calculou (juridico/dominio/prazos.calcular: CPC, intimação em
// 10/12/2026, 15 dias): "c" = dia do começo (não conta), número = dia contado, "f" = sábado ou domingo,
// "s" = suspensão de 20/12 a 20/01 (CPC, art. 220). Do 10/12/2026 ao 02/02/2027, um item por dia.
const AP_MEMORIA = ["c", 1, "f", "f", 2, 3, 4, 5, 6, "f", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s",
  "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", "s", 7, 8, "f", "f", 9, 10,
  11, 12, 13, "f", "f", 14, 15];
const AP_COMECO = Date.UTC(2026, 11, 10);

function apresentar(seguir) {
  const raiz = document.getElementById("apresentacao");
  if (!raiz) { seguir(); return; }
  const SAIDA = "cubic-bezier(0.16, 1, 0.3, 1)";
  // a mesma mola do CSS (--ap-mola): passa 2% do alvo e assenta
  const MOLA = getComputedStyle(raiz).getPropertyValue("--ap-mola").trim() || SAIDA;
  const reduzido = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const largo = matchMedia("(min-width: 1000px)");
  const observadores = [];
  const relogios = new Set();
  let saiu = false;

  const esperar = (ms) => new Promise((r) => {
    const t = setTimeout(() => { relogios.delete(t); r(); }, ms);
    relogios.add(t);
  });
  const observar = (alvos, opcoes, aoVer) => {
    const io = new IntersectionObserver(aoVer, opcoes);
    for (const a of alvos) io.observe(a);
    observadores.push(io);
    return io;
  };
  const animar = (alvo, quadros, opcoes) => (reduzido || !alvo.animate ? null : alvo.animate(quadros, opcoes));
  const fim = (a) => (a ? a.finished.catch(() => {}) : Promise.resolve());

  raiz.classList.add("ap-js");

  // ---------------------------------------------------------------- barra e revelar ao rolar
  const barra = document.getElementById("ap-barra");
  observar([document.getElementById("ap-sentinela")], {}, ([e]) => barra.toggleAttribute("data-rolou", !e.isIntersecting));
  // sobre as faixas escuras (a conferência, o fecho e o rodapé) a barra escurece junto: a faixa observada é a própria
  // barra, os 64 px do topo da janela, e muda com a altura da janela
  const escuras = raiz.querySelectorAll(".ap-conferencia, .ap-fecho, .ap-rodape");
  const sob = new Set();
  let ioEscuro = null;
  const montarEscuro = () => {
    if (saiu) return;
    if (ioEscuro) { ioEscuro.disconnect(); observadores.splice(observadores.indexOf(ioEscuro), 1); }
    sob.clear();
    ioEscuro = observar(escuras, { rootMargin: `0px 0px ${-Math.max(0, innerHeight - 64)}px 0px` }, (es) => {
      for (const e of es) { if (e.isIntersecting) sob.add(e.target); else sob.delete(e.target); }
      barra.toggleAttribute("data-escuro", sob.size > 0);
    });
  };
  montarEscuro();
  let tEscuro = 0;
  addEventListener("resize", () => { clearTimeout(tEscuro); tEscuro = setTimeout(montarEscuro, 150); });
  for (const grupo of [".ap-vigias", ".ap-garantias"]) {
    raiz.querySelectorAll(`${grupo} > [data-revelar]`).forEach((x, k) => x.style.setProperty("--k", String(k)));
  }
  observar(raiz.querySelectorAll("[data-revelar]"), { threshold: 0.18, rootMargin: "0px 0px -6% 0px" }, (es, io) => {
    for (const e of es) if (e.isIntersecting) { e.target.setAttribute("data-revelado", ""); io.unobserve(e.target); }
  });

  // ---------------------------------------------------------------- herói: o título entra palavra por palavra
  const heroi = document.getElementById("ap-heroi");
  const titulo = document.getElementById("ap-titulo");
  const palavras = dividir(titulo, "ap-p");
  const grifos = [...titulo.querySelectorAll(".ap-grifo .ap-p")];
  palavras.forEach((p, i) => animar(p,
    [{ opacity: 0, transform: "translateY(0.42em)", filter: "blur(8px)" }, { opacity: 1, transform: "none", filter: "blur(0)" }],
    { duration: 1150, delay: 140 + i * 62, easing: SAIDA, fill: "backwards" }));
  const depoisDoTitulo = 140 + palavras.length * 62;
  [heroi.querySelector(".ap-lide"), heroi.querySelector(".ap-acoes")].forEach((x, i) => animar(x,
    [{ opacity: 0, transform: "translateY(14px)", filter: "blur(4px)" }, { opacity: 1, transform: "none", filter: "blur(0)" }],
    { duration: 900, delay: depoisDoTitulo + 60 + i * 120, easing: SAIDA, fill: "backwards" }));
  animar(document.getElementById("ap-autos"), [{ opacity: 0, transform: "translateY(28px)" }, { opacity: 1, transform: "none" }],
    { duration: 1200, delay: 420, easing: SAIDA, fill: "backwards" });
  // o grifo em "fonte conferida": um traço só, que atravessa as duas palavras
  if (reduzido) heroi.setAttribute("data-grifado", "");
  else {
    let atraso = depoisDoTitulo + 180;
    grifos.forEach((g, i) => {
      const dur = i === 0 ? 300 : 460;
      animar(g, [{ backgroundSize: "0% 0.065em" }, { backgroundSize: "100% 0.065em" }],
        { duration: dur, delay: atraso, easing: i === 0 ? "cubic-bezier(0.55, 0, 1, 0.7)" : "cubic-bezier(0, 0.35, 0.3, 1)", fill: "both" });
      atraso += dur;
    });
  }

  // as etapas do caso: o marcador anda uma etapa por vez, sem pular; pausa fora da tela e com a aba escondida
  const etapas = document.getElementById("ap-etapas");
  const linhas = [...etapas.children];
  let etapa = -1, tEtapa = null, heroiVisivel = true;
  const marcarEtapa = (i) => {
    linhas.forEach((li, k) => {
      if (k < i) li.dataset.estado = "feita";
      else if (k === i) li.dataset.estado = "ativa";
      else delete li.dataset.estado;
    });
    etapas.style.setProperty("--pos", String(Math.max(i, 0)));
  };
  const podeAndar = () => heroiVisivel && !document.hidden && !saiu;
  const agendar = (ms) => { clearTimeout(tEtapa); tEtapa = setTimeout(proximaEtapa, ms); };
  const pausarEtapas = () => { clearTimeout(tEtapa); tEtapa = null; };
  function proximaEtapa() {
    tEtapa = null;
    if (!podeAndar()) return;
    if (etapa >= linhas.length - 1) {            // chegou ao fim: some, volta ao começo e anda de novo
      etapas.setAttribute("data-reiniciando", "");
      etapa = -1;
      marcarEtapa(-1);
      tEtapa = setTimeout(() => { etapas.removeAttribute("data-reiniciando"); proximaEtapa(); }, 760);
      return;
    }
    etapa += 1;
    marcarEtapa(etapa);
    etapas.setAttribute("data-andando", "");
    agendar(etapa === linhas.length - 1 ? 3000 : 1500);
  }
  if (reduzido) etapas.setAttribute("data-parado", "");
  else {
    agendar(1500);
    observar([heroi], { threshold: 0 }, ([e]) => {
      heroiVisivel = e.isIntersecting;
      if (heroiVisivel) { if (!tEtapa) agendar(700); } else pausarEtapas();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) pausarEtapas(); else if (!tEtapa && podeAndar()) agendar(700);
    });
  }

  // ---------------------------------------------------------------- Art. 2º: os dados viram marcadores
  const dados = [...raiz.querySelectorAll(".ap-dado")];
  const trocar = (d) => { d.textContent = d.dataset.marcador; d.setAttribute("data-trocado", ""); };
  if (reduzido) dados.forEach(trocar);
  else {
    observar([document.getElementById("ap-relato")], { threshold: 0.6 }, async ([e], io) => {
      if (!e.isIntersecting) return;
      io.disconnect();
      await esperar(450);
      for (const d of dados) {
        if (saiu) return;
        await fim(d.animate([{ transform: "scaleX(0)", transformOrigin: "left center" }, { transform: "scaleX(1)", transformOrigin: "left center" }],
          { duration: 300, easing: "cubic-bezier(0.55, 0, 0.8, 0.2)", pseudoElement: "::after", fill: "forwards" }));
        trocar(d);
        await fim(d.animate([{ transform: "scaleX(1)", transformOrigin: "right center" }, { transform: "scaleX(0)", transformOrigin: "right center" }],
          { duration: 460, easing: SAIDA, pseudoElement: "::after", fill: "forwards" }));
        await esperar(240);
      }
    });
  }

  // ---------------------------------------------------------------- Art. 3º: a conferência palavra por palavra
  const folha = document.getElementById("ap-folha");
  const chip = document.getElementById("ap-chip");
  const motivo = document.getElementById("ap-motivo");
  // os textos do motivo: o primeiro e o último são os do próprio sistema (dominio/verificacao.py e infra/leis.py)
  const MOTIVOS = { neutro: "artigo ainda não conferido por ferramenta", lendo: "lendo o artigo no MCP 'leis'…",
                    difere: "MCP 'leis': o trecho citado não está no texto do artigo" };
  const mostrarMotivo = (estado) => { motivo.dataset.estado = estado; motivo.textContent = MOTIVOS[estado]; };
  const passos = [...raiz.querySelectorAll(".ap-passo")];
  const ia = dividir(document.getElementById("ap-trecho-ia"), "ap-w");
  const lei = dividir(document.getElementById("ap-trecho-lei"), "ap-w");
  let m = 0;                                     // a primeira palavra que não casa ("cinco" × "5")
  while (m < ia.length && m < lei.length && ia[m].textContent === lei[m].textContent) m += 1;
  let mLei = m;                                  // na lei, a diferença vai até voltar a casar ("5 (cinco)")
  while (mLei < lei.length && ia[m + 1] && lei[mLei].textContent !== ia[m + 1].textContent) mLei += 1;
  const marcar = (w, estado) => { if (estado) w.dataset.w = estado; else delete w.dataset.w; };
  const nivelPalavras = (nivel) => {             // 0 = nada lido; 1 = lido até a diferença; 2 = diferença marcada
    mostrarMotivo(nivel >= 2 ? "difere" : nivel === 1 ? "lendo" : "neutro");
    ia.forEach((w, k) => marcar(w, !nivel ? "" : k < m ? "confere" : k === m ? (nivel >= 2 ? "difere" : "lendo") : nivel >= 2 ? "depois" : ""));
    lei.forEach((w, k) => marcar(w, !nivel ? "" : k < m ? "confere" : k < mLei ? (nivel >= 2 ? "difere" : "lendo") : nivel >= 2 ? "depois" : ""));
  };
  let passoAtual = 0, lido = false, lendo = false;
  async function ler() {
    lendo = true;
    mostrarMotivo("lendo");
    for (let k = 0; k < m; k += 1) {
      if (saiu) return;
      if (passoAtual === 0) { lendo = false; nivelPalavras(0); return; }
      marcar(ia[k], "lendo"); marcar(lei[k], "lendo");
      await esperar(70);
      marcar(ia[k], "confere"); marcar(lei[k], "confere");
    }
    await esperar(160);
    lendo = false;
    lido = true;
    nivelPalavras(passoAtual >= 2 ? 2 : passoAtual === 0 ? 0 : 1);
    if (passoAtual === 0) lido = false;
  }
  function aplicar(p) {
    passoAtual = p;
    folha.dataset.passo = String(p);
    passos.forEach((x) => x.toggleAttribute("data-ativo", Number(x.dataset.passo) === p));
    const verificada = p === 3;
    if (verificada && chip.dataset.estado !== "verificada") {
      animar(chip, [{ transform: "scale(0.9)" }, { transform: "scale(1)" }], { duration: 560, easing: MOLA });
    }
    chip.dataset.estado = verificada ? "verificada" : "pendente";
    chip.textContent = verificada ? "✓ verificada" : "◌ pendente";
    if (lendo) return;                           // a leitura em curso aplica o nível quando terminar
    if (p === 0) { lido = false; nivelPalavras(0); return; }
    if (lido || reduzido) { lido = true; nivelPalavras(p >= 2 ? 2 : 1); return; }
    ler();
  }
  // tela larga: os passos rolam e a folha fica parada ao lado
  observar(passos, { rootMargin: "-48% 0px -48% 0px" }, (es) => {
    if (!largo.matches) return;
    for (const e of es) if (e.isIntersecting) aplicar(Number(e.target.dataset.passo));
  });
  // tela estreita: a folha mostra a sequência sozinha quando aparece
  let tocou = false;
  observar([folha], { threshold: 0.55 }, async ([e]) => {
    if (largo.matches || tocou || !e.isIntersecting) return;
    tocou = true;
    if (reduzido) { aplicar(3); return; }
    aplicar(0); await esperar(500);
    aplicar(1); await esperar(m * 70 + 1300);
    aplicar(2); await esperar(2800);
    aplicar(3);
  });

  // ---------------------------------------------------------------- Art. 4º: o calendário do prazo
  montarCalendario(document.getElementById("ap-cal-grade"));

  // ---------------------------------------------------------------- navegação e Entrar
  document.getElementById("ap-como-funciona").addEventListener("click", () => {
    document.getElementById("ap-como").scrollIntoView({ behavior: reduzido ? "auto" : "smooth", block: "start" });
  });
  function entrar() {
    if (saiu) return;
    saiu = true;
    pausarEtapas();
    for (const io of observadores) io.disconnect();
    for (const t of relogios) clearTimeout(t);
    const mudar = async () => {
      document.body.classList.remove("apresentando");
      raiz.remove();
      window.scrollTo(0, 0);
      // a tela de entrar costuma chegar em milissegundos; a transição não espera mais que 800 ms por ela
      await Promise.race([Promise.resolve().then(seguir).catch(() => {}), new Promise((r) => setTimeout(r, 800))]);
    };
    if (reduzido || typeof document.startViewTransition !== "function") { mudar(); return; }
    const html = document.documentElement;
    html.classList.add("ap-saindo");
    const vt = document.startViewTransition(mudar);
    vt.finished.catch(() => {}).finally(() => html.classList.remove("ap-saindo"));
  }
  for (const b of raiz.querySelectorAll("[data-entrar]")) b.addEventListener("click", entrar);
}

// troca cada texto do elemento por <span class> palavra </span>, mantendo os espaços e os elementos de dentro
function dividir(no, classe) {
  const textos = [];
  const andar = document.createTreeWalker(no, NodeFilter.SHOW_TEXT);
  while (andar.nextNode()) textos.push(andar.currentNode);
  const spans = [];
  for (const t of textos) {
    const parte = document.createDocumentFragment();
    for (const p of t.textContent.split(/(\s+)/)) {
      if (!p) continue;
      if (/^\s+$/.test(p)) { parte.append(document.createTextNode(p)); continue; }
      const s = document.createElement("span");
      s.className = classe;
      s.textContent = p;
      parte.append(s);
      spans.push(s);
    }
    t.replaceWith(parte);
  }
  return spans;
}

function montarCalendario(grade) {
  const DIA = 86400000;
  const SEMANA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
  const MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
  const div = (classe, texto) => {
    const d = document.createElement("div");
    d.className = classe;
    if (texto !== undefined) d.textContent = texto;
    return d;
  };
  const span = (classe, texto) => {
    const s = document.createElement("span");
    s.className = classe;
    s.textContent = texto;
    return s;
  };
  grade.append(div("ap-cal-mes"));
  for (const s of SEMANA) grade.append(div("ap-cal-sem", s));
  const ultimo = AP_COMECO + (AP_MEMORIA.length - 1) * DIA;
  const segunda = AP_COMECO - ((new Date(AP_COMECO).getUTCDay() + 6) % 7) * DIA;
  for (let t = segunda, semana = 0; t <= ultimo; t += 7 * DIA, semana += 1) {
    let mes = semana === 0 ? MESES[new Date(t).getUTCMonth()] : "";
    for (let k = 0; k < 7; k += 1) {
      const d = new Date(t + k * DIA);
      if (d.getUTCDate() === 1) mes = MESES[d.getUTCMonth()];
    }
    grade.append(div("ap-cal-mes", mes));
    for (let k = 0; k < 7; k += 1) {
      const dia = t + k * DIA;
      const data = new Date(dia);
      const i = Math.round((dia - AP_COMECO) / DIA);
      const v = i >= 0 && i < AP_MEMORIA.length ? AP_MEMORIA[i] : null;
      const tipo = v === null ? "fora" : v === "c" ? "comeco" : v === "s" ? "suspenso" : v === "f" ? "fim" : "conta";
      const celula = div("ap-dia");
      celula.dataset.tipo = tipo;
      celula.style.setProperty("--n", String(v === null ? 0 : i));
      celula.append(span("ap-dia-data", String(data.getUTCDate())));
      const dataBr = `${String(data.getUTCDate()).padStart(2, "0")}/${String(data.getUTCMonth() + 1).padStart(2, "0")}/${data.getUTCFullYear()}`;
      if (tipo === "conta") {
        celula.append(span("ap-dia-n", String(v)));
        if (v === 15) { celula.setAttribute("data-vence", ""); celula.append(span("ap-dia-rotulo", "vence")); }
        celula.title = `${dataBr} · dia ${v}${v === 15 ? " (vencimento)" : ""}`;
      } else if (tipo === "comeco") {
        celula.append(span("ap-dia-rotulo", "intimação"));
        celula.title = `${dataBr} · intimação: o dia do começo não conta`;
      } else if (tipo === "suspenso") {
        if (i === AP_MEMORIA.indexOf("s")) celula.append(span("ap-dia-rotulo", "suspenso"));
        celula.title = `${dataBr} · não conta: suspensão de 20/12 a 20/01 (CPC, art. 220)`;
      } else if (tipo === "fim") {
        celula.title = `${dataBr} · não conta: ${data.getUTCDay() === 6 ? "sábado" : "domingo"}`;
      }
      grade.append(celula);
    }
  }
}
