// Tela (sem build): primeiro acesso (criar o administrador com o código local — sessão 06), entrar (senha + segundo
// fator), criar conta de cliente, esqueci a senha, ver os casos e conferir a
// análise de cada um. Módulo 1: o cliente conta o caso ("Contar um caso novo") e acompanha os dele; a equipe vê a triagem
// automática no caso, define a área quando ela não ficou clara e marca a identidade do cliente como conferida.
// Módulo 2 (sessão 07): o cliente escolhe um SERVIÇO no painel e FOTOGRAFA (câmera) ou envia os documentos; o sistema
// lê e identifica; a equipe vê a leitura e valida, recusa ou dispensa cada item do checklist.
// Segurança: todo texto entra no DOM por textContent (nada de innerHTML com dado); a chave de pedido da sessão fica no
// sessionStorage (isolado por origem, com a porta) e vai no cabeçalho de todo pedido. A tela de verdade é o módulo 1.
"use strict";

const STATUS = {
  rascunho: "Rascunho", triagem: "Em triagem", aguardando_documentos: "Aguardando documentos",
  documentos_completos: "Documentos completos", em_analise: "Em análise", pendente: "Pendente (fonte sem verificação)",
  analise_concluida: "Análise concluída", em_revisao: "Em revisão", correcao_solicitada: "Correção solicitada",
  aprovado: "Aprovado", recusado: "Recusado", enviado_cliente: "Enviado ao cliente", em_execucao: "Em execução",
  monitoramento: "Monitoramento", encerrado: "Encerrado",
};
const URGENCIA = { urgente: "⚠ urgente", atencao: "● atenção", nenhuma: "—" };
let AREAS = {};
let EU = null;
let PRIMEIRO_PENDENTE = false;   // sem administrador ainda: a tela de entrar mostra o botão do primeiro acesso

// ------------------------------------------------------------------ utilidades
function el(tag, attrs, ...filhos) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "classe") n.className = v;
    else if (k === "ao_clicar") n.addEventListener("click", v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : String(v));
  }
  for (const f of filhos.flat()) {
    if (f === null || f === undefined || f === false) continue;
    n.append(f instanceof Node ? f : document.createTextNode(String(f)));
  }
  return n;
}

async function api(metodo, caminho, corpo) {
  const cab = { "Accept": "application/json", "X-Advocacia-App": "1" };
  const chave = sessionStorage.getItem("chave");
  if (chave) cab["X-Advocacia-Chave"] = chave;
  if (corpo !== undefined) cab["Content-Type"] = "application/json";
  const r = await fetch(caminho, { method: metodo, headers: cab, credentials: "same-origin",
                                   body: corpo === undefined ? undefined : JSON.stringify(corpo) });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(dados.erro || `HTTP ${r.status}`);
    e.status = r.status; e.codigo = dados.codigo; e.problemas = dados.problemas;
    throw e;
  }
  return dados;
}

function cabecalhos(extra) {
  const cab = { "Accept": "application/json", "X-Advocacia-App": "1", ...(extra || {}) };
  const chave = sessionStorage.getItem("chave");
  if (chave) cab["X-Advocacia-Chave"] = chave;
  return cab;
}

async function enviarBytes(caminho, corpo) {
  // o arquivo vai no CORPO, sem formulário; o servidor confere o tipo pelos primeiros bytes
  const r = await fetch(caminho, { method: "POST", credentials: "same-origin", body: corpo,
                                   headers: cabecalhos({ "Content-Type": "application/octet-stream" }) });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(dados.erro || `HTTP ${r.status}`); e.status = r.status; throw e; }
  return dados;
}

async function baixarBlob(caminho) {
  const r = await fetch(caminho, { credentials: "same-origin", headers: cabecalhos() });
  if (!r.ok) {
    const dados = await r.json().catch(() => ({}));
    const e = new Error(dados.erro || `HTTP ${r.status}`); e.status = r.status; throw e;
  }
  return r.blob();
}

function mostrar(...filhos) {
  // achata listas (blocoAnalise devolve várias partes) e ignora vazios (aviso() sem mensagem devolve null):
  // sem isto, a tela mostrava "[object HTMLDivElement],…" e "null" (achado nas capturas de tela da sessão 04)
  const t = document.getElementById("tela");
  t.replaceChildren(...filhos.flat(Infinity).filter((f) => f !== null && f !== undefined && f !== false));
}

function erro(e) {
  return el("p", { classe: "erro", role: "alert" }, e.message, e.problemas ? ` — ${e.problemas.join("; ")}` : "");
}

function seloUrgencia(u) {
  return el("span", { classe: `selo ${u}` }, URGENCIA[u] || u);
}

// ------------------------------------------------------------------ entrar (senha → código do aplicativo)
function aviso(msg, classe) {
  return msg ? el("p", { classe: classe || "erro", role: classe ? "status" : "alert" }, msg) : null;
}

function campoSenhaNova(rotulo) {
  return el("input", { type: "password", required: true, autocomplete: "new-password", minlength: "12", maxlength: "128",
                       "aria-label": rotulo });
}

// compacto (29/12/2026): as duas perguntas de quem não entra, uma linha cada
function linksDeFora() {
  return el("ul", { classe: "entrada-ajuda" },
    el("li", {}, el("b", {}, "Não tem conta?"), " ", el("a", { href: "#/cadastro" }, "Criar conta de cliente")),
    el("li", {}, el("b", {}, "Esqueceu a senha?"), " ", el("a", { href: "#/esqueci" }, "Receber um link no e-mail")));
}

// O fundo da entrada (29/12/2026, pedido do adm: "uma imagem que tenha relação com o produto"): a contagem de um prazo,
// como na apresentação. O dia do começo não conta, sábado e domingo ficam de fora, um feriado suspende, e o último dia vem na
// cor da marca. É enfeite (aria-hidden): os números não são de caso nenhum. Feito de <span>, sem innerHTML.
function fundoDaEntrada() {
  const dias = [];
  let contado = 0;
  for (let d = 0; d < 42; d++) {
    const fds = d % 7 === 0 || d % 7 === 6;
    let classe = "", texto = "";
    if (d === 3) { classe = "comeco"; texto = "·"; }
    else if (d > 3 && contado < 15) {
      if (fds) classe = "fds";
      else if (d === 15) classe = "feriado";
      else { contado += 1; texto = String(contado); classe = contado === 15 ? "fim" : "conta"; }
    } else if (fds) classe = "fds";
    dias.push(el("span", { classe }, texto));
  }
  return el("div", { classe: "entrada-fundo", "aria-hidden": "true" }, el("div", { classe: "entrada-cal" }, dias));
}

async function entrou(r) {
  sessionStorage.setItem("chave", r.chave_sessao);
  history.replaceState(null, "", "#/");
  await iniciar();
}

function blocoPrimeiroAcesso() {
  // sessão 06 (pedido do usuário: "inclua um botão de primeiro acesso para criar a conta adm"): só aparece enquanto não
  // existe administrador; quem cria precisa do código que o app gravou NESTE computador (prova de que está na máquina)
  if (!PRIMEIRO_PENDENTE) return null;
  return el("div", { classe: "primeiro-acesso", role: "region", "aria-label": "Primeiro acesso" },
    el("p", {}, el("b", {}, "Ainda não há administrador."), " Crie a conta de administrador do escritório para começar."),
    el("button", { type: "button", ao_clicar: () => { location.hash = "#/primeiro-acesso"; } },
      "Primeiro acesso: criar a conta de administrador"));
}

function telaEntrar(msg, ok) {
  const email = el("input", { type: "email", required: true, autocomplete: "username" });
  const senha = el("input", { type: "password", required: true, autocomplete: "current-password" });
  const f = el("form", { classe: "linha cartao entrada" },
    el("h1", {}, "Entrar"), aviso(msg), aviso(ok, "ok"), blocoPrimeiroAcesso(),
    el("label", {}, "E-mail", email), el("label", {}, "Senha", senha), el("button", { type: "submit" }, "Entrar"),
    linksDeFora());
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const r = await api("POST", "/api/auth/entrar", { email: email.value, senha: senha.value });
      if (r.etapa === "segundo_fator") return telaCodigo(r.desafio);
      await entrou(r);
    } catch (e) { telaEntrar(e.message); }
  });
  mostrar(fundoDaEntrada(), f);
}

function telaCodigo(desafio, msg) {
  const codigo = el("input", { required: true, autocomplete: "one-time-code", inputmode: "numeric", maxlength: "40",
                               "aria-describedby": "dica-codigo" });
  const f = el("form", { classe: "linha cartao" },
    el("h1", {}, "Verificação em duas etapas"), aviso(msg),
    el("p", { id: "dica-codigo", classe: "apagado pequeno" },
      "Digite os 6 números que aparecem agora no aplicativo autenticador. Perdeu o celular? Digite um dos seus ",
      "códigos de recuperação (cada um vale uma vez)."),
    el("label", {}, "Código", codigo), el("button", { type: "submit" }, "Confirmar"),
    el("p", { classe: "pequeno" }, el("a", { href: "#/", ao_clicar: () => telaEntrar() }, "← voltar")));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await entrou(await api("POST", "/api/auth/segundo-fator", { desafio, codigo: codigo.value })); }
    catch (e) {
      if (e.status === 401 && /venceu/.test(e.message)) return telaEntrar(e.message);
      telaCodigo(desafio, e.message);
    }
  });
  mostrar(f);
  codigo.focus();
}

function telaTrocarSenha(msg) {
  const atual = el("input", { type: "password", required: true, autocomplete: "current-password" });
  const nova = campoSenhaNova("Nova senha");
  const f = el("form", { classe: "linha cartao" },
    el("h1", {}, "Troque a senha provisória"), el("p", { classe: "apagado pequeno" }, "Use pelo menos 12 caracteres; uma frase curta funciona bem."),
    aviso(msg),
    el("label", {}, "Senha atual (provisória)", atual), el("label", {}, "Nova senha", nova), el("button", { type: "submit" }, "Trocar"));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("POST", "/api/auth/trocar-senha", { atual: atual.value, nova: nova.value }); await iniciar(); }
    catch (e) { telaTrocarSenha(e.message); }
  });
  mostrar(f);
}

// ------------------------------------------------------------------ cadastrar o segundo fator (obrigatório)
function blocoCodigosRecuperacao(codigos, aoTerminar) {
  const texto = codigos.join("\n");
  return el("div", { classe: "cartao" },
    el("h2", {}, "Seus códigos de recuperação"),
    el("p", {}, "Guarde num lugar FORA deste computador (papel, cofre de senhas). Cada código entra UMA vez, se você ",
      "perder o celular. Eles não aparecem de novo."),
    el("pre", { classe: "codigos" }, texto),
    el("div", { classe: "botoes" },
      el("button", { type: "button", classe: "fantasma", ao_clicar: async (ev) => {
        try { await navigator.clipboard.writeText(texto); ev.target.textContent = "Copiado ✓"; }
        catch { ev.target.textContent = "Não deu para copiar: selecione e copie à mão"; }
      } }, "Copiar"),
      el("button", { type: "button", ao_clicar: aoTerminar }, "Já guardei, continuar")));
}

function telaCadastrarFator(msg) {
  const comecar = el("button", { type: "button" }, "Gerar o QR code");
  const caixa = el("div", {});
  comecar.addEventListener("click", async () => {
    let d;
    try { d = await api("POST", "/api/auth/segundo-fator/iniciar"); } catch (e) { return telaCadastrarFator(e.message); }
    const codigo = el("input", { required: true, autocomplete: "one-time-code", inputmode: "numeric", maxlength: "6" });
    const img = String(d.qr).startsWith("data:image/svg+xml;base64,")
      ? el("img", { src: d.qr, alt: "QR code para o aplicativo autenticador", width: "220", height: "220", classe: "qr" }) : null;
    const f = el("form", { classe: "linha" },
      el("p", {}, "1. No aplicativo autenticador (Google ou Microsoft Authenticator, 2FAS, Aegis…), toque em adicionar ",
        "conta e leia o QR code:"),
      img,
      el("p", { classe: "pequeno" }, "Sem câmera? Escolha \"inserir chave\" (baseada em tempo) e digite: ",
        el("code", {}, d.segredo.match(/.{1,4}/g).join(" "))),
      el("label", {}, "2. Digite o código de 6 números que apareceu", codigo),
      el("button", { type: "submit" }, "Confirmar"));
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try {
        const r = await api("POST", "/api/auth/segundo-fator/confirmar", { codigo: codigo.value });
        sessionStorage.setItem("chave", r.chave_sessao);      // sessão NOVA (a de antes valia só com a senha)
        EU = r.usuario;
        atualizarMenu();
        mostrar(el("h1", {}, "Verificação em duas etapas ativada ✓"), blocoCodigosRecuperacao(r.codigos_recuperacao, iniciar));
      } catch (e) { f.prepend(aviso(e.message)); }
    });
    caixa.replaceChildren(f);
    comecar.remove();
    codigo.focus();
  });
  mostrar(el("div", { classe: "cartao" },
    el("h1", {}, "Ative a verificação em duas etapas"), aviso(msg),
    el("p", {}, "Para proteger os dados sob sigilo, toda conta entra com a senha E com um código de 6 números que muda ",
      "a cada 30 segundos no seu celular. Leva um minuto, uma vez só."),
    comecar, caixa));
}

// ------------------------------------------------------------------ cadastro do cliente, esqueci, redefinir
const PASTA_CODIGO = "%LOCALAPPDATA%\\AppAdvocacia\\primeiro-acesso.txt";

function telaPrimeiroAcesso(msg) {
  if (!PRIMEIRO_PENDENTE) {
    history.replaceState(null, "", "#/");
    return telaEntrar(null, "O administrador já foi criado: entre com o e-mail e a senha dele.");
  }
  const codigo = el("input", { required: true, maxlength: "20", autocomplete: "off", spellcheck: "false",
                               pattern: "[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}", placeholder: "XXXXXX-XXXXXX-XXXXXX",
                               "aria-describedby": "dica-codigo-pa" });
  const nome = el("input", { required: true, maxlength: "120", autocomplete: "name" });
  const email = el("input", { type: "email", required: true, maxlength: "200", autocomplete: "username" });
  const senha = campoSenhaNova("Senha"), senha2 = campoSenhaNova("Repita a senha");
  const botao = el("button", { type: "submit" }, "Criar a conta de administrador");
  const f = el("form", { classe: "linha cartao largo" },
    el("h1", {}, "Primeiro acesso"), aviso(msg),
    el("p", { classe: "apagado pequeno" }, "Esta conta administra o site: cria as contas da equipe, vê a auditoria e ",
      "atende os pedidos de privacidade. Ela só pode ser criada uma vez, neste computador."),
    el("div", { id: "dica-codigo-pa", classe: "cartao pequeno" },
      el("b", {}, "Onde está o código: "), "no arquivo ", el("code", {}, "primeiro-acesso.txt"), ", que o app gravou neste ",
      "computador. Para abrir: aperte ", el("kbd", {}, "Windows"), " + ", el("kbd", {}, "R"), ", cole ",
      el("code", {}, PASTA_CODIGO), " e aperte Enter. O código vale uma vez; depois de criar a conta, o arquivo some."),
    el("label", {}, "Código do primeiro acesso", codigo),
    el("label", {}, "Seu nome", nome),
    el("label", {}, "E-mail (o de entrar; não pode ser o de uma conta de cliente)", email),
    el("label", {}, "Senha (pelo menos 12 caracteres; uma frase curta funciona bem)", senha),
    el("label", {}, "Repita a senha", senha2),
    botao,
    el("p", { classe: "pequeno" }, el("a", { href: "#/" }, "← voltar para entrar")));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (botao.disabled) return;
    if (senha.value !== senha2.value) return telaPrimeiroAcesso("as duas senhas não são iguais");
    botao.disabled = true;
    try {
      await api("POST", "/api/auth/primeiro-acesso", { codigo: codigo.value.trim().toUpperCase(), nome: nome.value,
                                                        email: email.value, senha: senha.value });
      PRIMEIRO_PENDENTE = false;
      history.replaceState(null, "", "#/");
      telaEntrar(null, "Conta de administrador criada. Entre com o e-mail e a senha; em seguida o site pede para " +
                       "cadastrar o aplicativo autenticador (2ª etapa).");
    } catch (e) {
      if (e.status === 429) return telaPrimeiroAcesso(e.message);
      botao.disabled = false;
      f.querySelectorAll("p.erro").forEach((p) => p.remove());
      f.insertBefore(erro(e), f.children[1]);
      window.scrollTo(0, 0);
    }
  });
  mostrar(f);
  codigo.focus();
}

function telaCadastro(msg) {
  const pf = el("input", { type: "radio", name: "tipo", value: "pf", checked: true });
  const pj = el("input", { type: "radio", name: "tipo", value: "pj" });
  const nome = el("input", { required: true, maxlength: "120", autocomplete: "name" });
  const email = el("input", { type: "email", required: true, maxlength: "200", autocomplete: "email" });
  const doc = el("input", { required: true, maxlength: "20", inputmode: "numeric" });
  const tel = el("input", { type: "tel", maxlength: "30", autocomplete: "tel" });
  const senha = campoSenhaNova("Senha"), senha2 = campoSenhaNova("Repita a senha");
  const termo = el("input", { type: "checkbox", required: true });
  const ia = el("input", { type: "checkbox" });
  const f = el("form", { classe: "linha cartao largo" },
    el("h1", {}, "Criar conta de cliente"), aviso(msg),
    el("p", { classe: "erro pequeno" }, "Termo de privacidade em RASCUNHO: não use com clientes reais até o advogado aprovar."),
    el("p", { classe: "apagado pequeno" }, "A conta da equipe do escritório é criada pelo administrador; esta tela é para clientes."),
    el("fieldset", {}, el("legend", {}, "Você é"), el("label", { classe: "opcao" }, pf, "pessoa física (CPF)"),
      el("label", { classe: "opcao" }, pj, "empresa (CNPJ)")),
    el("label", {}, "Nome completo ou razão social", nome), el("label", {}, "E-mail", email),
    el("label", {}, "CPF ou CNPJ (só números ou com pontos)", doc), el("label", {}, "Telefone (opcional)", tel),
    el("label", {}, "Senha (pelo menos 12 caracteres; uma frase curta funciona bem)", senha),
    el("label", {}, "Repita a senha", senha2),
    el("label", { classe: "opcao" }, termo, el("span", {}, "Li e aceito o ",
      el("a", { href: "/termo.html", target: "_blank", rel: "noopener" }, "termo de privacidade"),
      " para o atendimento jurídico (obrigatório).")),
    el("label", { classe: "opcao" }, ia, el("span", {}, "Aceito que o meu relato, sem nome nem documentos, seja analisado por ",
      "inteligência artificial para preparar o rascunho do advogado (opcional; dá para desfazer depois).")),
    el("button", { type: "submit" }, "Criar conta"),
    el("p", { classe: "pequeno" }, el("a", { href: "#/" }, "← já tenho conta")));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (senha.value !== senha2.value) return telaCadastro("as duas senhas não são iguais");
    try {
      const r = await api("POST", "/api/auth/cadastro", {
        tipo: pj.checked ? "pj" : "pf", nome: nome.value, email: email.value, documento: doc.value,
        telefone: tel.value || null, senha: senha.value, aceite_atendimento: termo.checked, aceite_ia: ia.checked });
      history.replaceState(null, "", "#/");
      mostrar(el("div", { classe: "cartao" }, el("h1", {}, "Confira o seu e-mail"), el("p", { role: "status" }, r.mensagem),
        el("p", { classe: "apagado pequeno" }, "Sem e-mail configurado (demonstração), a mensagem fica na caixa de saída ",
          "local do computador do app: %LOCALAPPDATA%\\AppAdvocacia…\\caixa-de-saida."),
        el("p", {}, el("a", { href: "#/" }, "← voltar para entrar"))));
    } catch (e) { f.prepend(aviso(e.message)); window.scrollTo(0, 0); }
  });
  mostrar(f);
}

function telaEsqueci(msg) {
  const email = el("input", { type: "email", required: true, maxlength: "200", autocomplete: "email" });
  const f = el("form", { classe: "linha cartao" },
    el("h1", {}, "Esqueci a senha"), aviso(msg),
    el("p", { classe: "apagado pequeno" }, "Mandamos um link de uso único (vale 30 minutos) para o e-mail da conta."),
    el("label", {}, "E-mail", email), el("button", { type: "submit" }, "Mandar o link"),
    el("p", { classe: "pequeno" }, el("a", { href: "#/" }, "← voltar")));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const r = await api("POST", "/api/auth/esqueci", { email: email.value });
      mostrar(el("div", { classe: "cartao" }, el("h1", {}, "Pronto"), el("p", { role: "status" }, r.mensagem),
        el("p", {}, el("a", { href: "#/" }, "← voltar para entrar"))));
    } catch (e) { telaEsqueci(e.message); }
  });
  mostrar(f);
}

function telaConfirmarCadastro(token, msg) {
  history.replaceState(null, "", "#/confirmar-cadastro");   // o token sai da barra e do histórico
  const b = el("button", { type: "button" }, "Confirmar e criar a minha conta");
  b.addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/auth/cadastro/confirmar", { token });
      history.replaceState(null, "", "#/");
      telaEntrar(null, r.mensagem);
    } catch (e) { history.replaceState(null, "", "#/"); telaEntrar(e.message); }
  });
  mostrar(el("div", { classe: "cartao" }, el("h1", {}, "Confirmar o cadastro"), aviso(msg),
    el("p", {}, "Este link prova que o e-mail é seu. Ao confirmar, a sua conta de cliente é criada."), b));
}

function telaRedefinir(token, msg) {
  history.replaceState(null, "", "#/redefinir");          // o token sai da barra e do histórico do navegador
  const nova = campoSenhaNova("Nova senha"), nova2 = campoSenhaNova("Repita a nova senha");
  const f = el("form", { classe: "linha cartao" },
    el("h1", {}, "Criar uma senha nova"), aviso(msg),
    el("label", {}, "Nova senha (pelo menos 12 caracteres)", nova), el("label", {}, "Repita a nova senha", nova2),
    el("button", { type: "submit" }, "Gravar"));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (nova.value !== nova2.value) return telaRedefinir(token, "as duas senhas não são iguais");
    try {
      const r = await api("POST", "/api/auth/redefinir", { token, nova: nova.value });
      history.replaceState(null, "", "#/");
      sessionStorage.removeItem("chave");           // as sessões da conta caíram no servidor
      EU = null;
      document.getElementById("menu").hidden = true;
      telaEntrar(null, r.mensagem);
    } catch (e) {
      if (e.status === 401) { history.replaceState(null, "", "#/"); return telaEntrar(e.message); }
      telaRedefinir(token, e.message);
    }
  });
  mostrar(f);
}

// ------------------------------------------------------------------ casos
async function telaCasos() {
  let dados;
  try { dados = await api("GET", "/api/casos"); } catch (e) { return mostrar(erro(e)); }
  const linhas = dados.casos.map((c) => {
    const tr = el("tr", { classe: "clicavel", tabindex: "0" },
      el("td", {}, c.numero, c.alertas ? [" ", el("span", { classe: "selo novo", title: "alerta novo no caso (processo, certidão ou lei citada)" }, `🔔 ${c.alertas}`)] : null),
      el("td", {}, AREAS[c.area] || c.area || "sem área"), el("td", {}, STATUS[c.status] || c.status),
      el("td", {}, seloUrgencia(c.urgencia)), el("td", { classe: "apagado pequeno" }, c.atualizado_em.replace("T", " ").replace("Z", " UTC")));
    const abrir = () => { location.hash = `#/caso/${c.id}`; };
    tr.addEventListener("click", abrir);
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter") abrir(); });
    return tr;
  });
  mostrar(el("h1", {}, "Casos"), blocoHoje(),
    el("p", { classe: "apagado pequeno" }, `${dados.casos.length} caso(s) que você pode ver. Clique para abrir — a abertura fica registrada.`),
    EU.papel === "admin" ? blocoCopias() : null,
    EU.papel === "admin" ? blocoExemplos() : null,
    el("table", { id: "guia-lista-casos" }, el("thead", {}, el("tr", {}, el("th", {}, "Número"), el("th", {}, "Área"), el("th", {}, "Status"),
      el("th", {}, "Urgência"), el("th", {}, "Atualizado"))), el("tbody", {}, linhas)));
}

function blocoCopias() {
  // sessão 08: o site real passou a ter cópia de segurança (ao subir e a cada 24 h); o administrador vê e pode fazer agora
  const caixa = el("p", { classe: "pequeno apagado", id: "guia-copias" }, "Cópia de segurança…");
  const desenhar = (e) => {
    const botao = el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
      botao.disabled = true;
      try { desenhar(await api("POST", "/api/admin/copias")); } catch (err) { botao.disabled = false; caixa.append(erro(err)); }
    } }, "Fazer agora");
    const u = e.ultima, p = e.prova;
    const provar = el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
      provar.disabled = true;
      provar.textContent = "Provando…";
      try { desenhar(await api("POST", "/api/admin/copias/prova")); }
      catch (err) { provar.disabled = false; provar.textContent = "Provar agora"; caixa.append(erro(err)); }
    } }, "Provar agora");
    caixa.replaceChildren(...[el("strong", {}, "Cópia de segurança: "),
      u ? `a última em ${horaDaqui(u.criada_em)} (${e.quantas} guardadas de ${e.guarda}; ${u.arquivos} arquivo(s); banco conferido: ${u.integridade}) em ${e.pasta}. `
        : "ainda nenhuma. ", e.aplica ? botao : null,
      // sessão 30: a cópia que nunca foi aberta não garante nada
      u && e.aplica ? el("span", { classe: `bloco${p && !p.ok ? " erro" : ""}`, role: "status" }, el("strong", {}, "Prova da cópia: "),
        !p ? "ainda não feita. Uma vez por mês, o sistema restaura a mais nova num lugar à parte e confere se tudo abre. "
          : p.ok ? `a de ${horaDaqui(p.em)} abriu. ${plural(p.dados_cifrados, "dado cifrado", "dados cifrados")}, ${plural(p.documentos, "documento", "documentos")} e a auditoria conferem. `
            : `a de ${horaDaqui(p.em)} NÃO passou: ${p.motivo}. Faça uma cópia nova e prove de novo. `, provar) : null].filter(Boolean));
  };
  api("GET", "/api/admin/copias").then(desenhar).catch((err) => caixa.replaceChildren(erro(err)));
  return caixa;
}

function blocoExemplos() {
  // sessão 08 (pedido do usuário): a demonstração na conta do administrador, que se apaga depois
  const caixa = el("div", { classe: "cartao exemplos" }, el("p", { classe: "apagado pequeno" }, "Exemplos de demonstração…"));
  const desenhar = (e) => {
    const botao = el("button", { type: "button", classe: e.carregados ? "fantasma" : "", ao_clicar: async () => {
      if (e.carregados && !confirm("Apagar TODOS os exemplos (casos EXEMPLO-…, as contas e os arquivos de exemplo)? " +
          "A auditoria continua registrando que eles existiram.")) return;
      botao.disabled = true;
      caixa.append(el("p", { classe: "pequeno", role: "status" }, e.carregados ? "Apagando…" : "Montando os exemplos (as fotos passam pelo OCR)…"));
      try { await api(e.carregados ? "DELETE" : "POST", "/api/admin/exemplos"); await telaCasos(); }
      catch (err) { botao.disabled = false; caixa.append(erro(err)); }
    } }, e.carregados ? "Apagar os exemplos" : "Carregar os exemplos");
    caixa.replaceChildren(
      el("p", {}, el("strong", {}, "Exemplos de demonstração: "), e.carregados
        ? `${e.casos} casos fictícios (números EXEMPLO-…), 2 advogados e 1 cliente de exemplo. Os logins estão em ${e.acesso || "exemplos-acesso.txt"}; ` +
          "o código do 2º fator: python -m juridico codigo-exemplos."
        : "carregue casos fictícios em todas as etapas, com contas de exemplo (advogados e cliente), para mostrar como o site funciona. Dá para apagar depois."),
      botao);
  };
  api("GET", "/api/admin/exemplos").then(desenhar).catch((err) => caixa.replaceChildren(erro(err)));
  return caixa;
}

function lista(itens, fazer) {
  return itens && itens.length ? el("ul", {}, itens.map((x) => el("li", {}, fazer(x)))) : el("p", { classe: "apagado" }, "—");
}

// sessão 10 (módulo 3 mínimo): o advogado pede o rascunho da IA. O que vai para a IA e o que volta passam por regras
// em código (relato conferido, consentimento do cliente, verificador de fontes); a tela só explica e mostra.
const STATUS_PEDE_IA = ["documentos_completos", "pendente", "correcao_solicitada", "em_analise"];

// sessão 13: a chamada da IA roda numa FILA em segundo plano. Enquanto a tarefa não termina, a tela consulta só o
// andamento (rota leve, sem o conteúdo do caso) e recarrega o caso quando algo muda.
let VIGIA_ANALISE = null;
const horaLocal = (iso) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
const emCurso = (a) => !!(a && !a.concluida_em && a.fila && ["pendente", "rodando"].includes(a.fila.status));

function textoFila(f) {
  if (f.status === "rodando") return "A IA está escrevendo o rascunho (costuma levar de um a alguns minutos).";
  if (f.tentativas > 0) {
    return `A tentativa ${f.tentativas} de ${f.tentativas_max} falhou (${f.erro || "erro"}). ` +
      `Nova tentativa às ${horaLocal(f.rodar_depois_de)}, sozinha.`;
  }
  return "Na fila: a análise roda em segundo plano. Pode sair desta página; ela continua.";
}

function vigiarAnalise(c) {
  clearTimeout(VIGIA_ANALISE);
  if (!emCurso(c.analise)) return;
  const antes = JSON.stringify([c.status, c.analise.fila.status, c.analise.fila.tentativas]);
  VIGIA_ANALISE = setTimeout(async () => {
    if (location.hash !== `#/caso/${c.id}`) return;               // saiu da página: para de consultar
    try {
      const a = await api("GET", `/api/casos/${encodeURIComponent(c.id)}/analise/andamento`);
      const agora = JSON.stringify([a.status, a.fila && a.fila.status, a.fila && a.fila.tentativas]);
      if (agora !== antes || a.concluida_em) return telaCaso(c.id);
      vigiarAnalise(c);
    } catch { vigiarAnalise(c); }
  }, 4000);
}

function blocoPedirAnalise(c) {
  if (!STATUS_PEDE_IA.includes(c.status)) return null;
  vigiarAnalise(c);
  const caixa = el("div", { classe: "cartao" }, el("p", { classe: "apagado pequeno" }, "Conferindo a análise por IA…"));
  api("GET", "/api/ia").then((ia) => {
    const rodando = emCurso(c.analise);
    const botao = el("button", { type: "button", disabled: !ia.ligada || rodando, ao_clicar: async () => {
      if (botao.disabled) return;
      botao.disabled = true;
      botao.textContent = "Pondo na fila…";
      try { await api("POST", `/api/casos/${encodeURIComponent(c.id)}/analise`); await telaCaso(c.id); }
      catch (e) { botao.disabled = false; botao.textContent = "Gerar análise da IA"; caixa.append(erro(e)); }
    } }, rodando ? "Análise em andamento…" : "Gerar análise da IA");
    const falhou = c.analise && c.analise.erro && !rodando;
    caixa.replaceChildren(...[            // replaceChildren escreve "null" como texto: os vazios saem antes
      el("p", {}, ia.explicacao),
      el("p", { classe: "apagado pequeno" }, "A IA recebe só o relato pseudonimizado (conferido pela equipe), a área, a " +
        "urgência e a lista de documentos — o texto lido das fotos não vai. Cada afirmação passa pelo verificador de " +
        "fontes, e nada chega ao cliente sem a aprovação do advogado."),
      rodando ? el("p", { role: "status" }, textoFila(c.analise.fila)) : null,
      falhou ? el("p", { classe: "erro", role: "alert" }, `A última tentativa falhou: ${c.analise.erro}`) : null,
      botao].filter(Boolean));
  }).catch((e) => caixa.replaceChildren(erro(e)));
  return caixa;
}

function blocoAnalise(a, caso) {
  const podeConferir = caso && caso.status === "em_revisao" && EU && EU.papel === "advogado";
  if (!a) return el("p", { classe: "apagado" }, "Ainda não há análise.");
  const r = a.resposta || {};
  const afirm = new Map((a.afirmacoes || []).map((x) => [x.codigo, x]));
  const partes = [];
  if (r.recusa) {
    partes.push(el("div", { classe: "cartao recusa", role: "alert" }, el("strong", {}, `Pedido recusado (${r.recusa.motivo})`),
      el("p", {}, r.recusa.explicacao)));
  }
  partes.push(el("div", { classe: "cartao" },
    el("p", {}, el("strong", {}, "Área: "), AREAS[r.area?.codigo] || r.area?.codigo || "—",
      ` (confiança ${r.area?.confianca || "—"}) — `, r.area?.motivo || ""),
    r.area?.outras_areas?.length ? el("p", {}, el("strong", {}, "Também: "), r.area.outras_areas.map((x) => AREAS[x] || x).join(", ")) : null,
    el("p", {}, el("strong", {}, "Urgência: "), seloUrgencia(r.urgencia?.nivel || "nenhuma"), " ", r.urgencia?.explicacao || ""),
    el("p", { classe: "apagado pequeno" }, `Análise v${a.versao} · ${a.modelo} · formato ${a.schema_valido ? "válido" : "INVÁLIDO"}`)));
  partes.push(el("h2", {}, "Resumo dos fatos"), el("div", { classe: "cartao" }, r.resumo_dos_fatos || "—"));
  partes.push(el("h2", {}, "O que fazer"), el("div", { classe: "cartao" }, r.o_que_fazer || "—"));
  partes.push(el("h2", {}, "Passo a passo"), (r.passo_a_passo || []).length ? el("ol", {}, r.passo_a_passo.map((p) =>
    el("li", {}, p.acao, el("span", { classe: "apagado pequeno" }, ` — ${p.responsavel}`,
      p.prazo ? ` · prazo: ${p.prazo.descricao} (${p.prazo.regra}${p.prazo.data_limite ? `, até ${p.prazo.data_limite}` : ""})` : "",
      p.fundamentos?.length ? ` · fundamentos: ${p.fundamentos.join(", ")}` : "")))) : el("p", { classe: "apagado" }, "—"));
  partes.push(el("h2", {}, "Afirmações e fontes"), el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, "Id"), el("th", {}, "Afirmação"), el("th", {}, "Fonte"), el("th", {}, "Verificação"))),
    el("tbody", {}, (r.afirmacoes || []).map((x) => {
      const banco = afirm.get(x.id) || x;
      return el("tr", {}, el("td", {}, x.id),
        el("td", {}, x.texto, x.trecho_citado ? el("blockquote", {}, x.trecho_citado) : null),
        el("td", {}, `${x.fonte_id || "sem fonte"} ${x.artigo || ""}`),
        el("td", {}, el("span", { classe: `selo ${banco.verificacao}` }, SELO_VERIFICACAO[banco.verificacao] || "◌ pendente"),
          banco.verificacao === "verificada" && banco.verificada_por ? el("div", { classe: "apagado pequeno" },
            QUEM_CONFERIU[banco.verificada_por] || banco.verificada_por,
            /^https:\/\//.test(banco.url_oficial || "") ? [" · ", el("a", { href: banco.url_oficial, target: "_blank", rel: "noopener noreferrer" }, "texto oficial")] : null) : null,
          banco.motivo_pendencia ? el("div", { classe: "apagado pequeno" }, banco.motivo_pendencia) : null,
          podeConferir && banco.verificacao !== "verificada" ? el("div", { classe: "botoes" },
            el("button", { type: "button", classe: "fantasma pequeno", title: "Li o artigo na fonte oficial e confere",
              ao_clicar: () => conferirFonte(caso, x.id, "verificada") }, "✓ Conferi"),
            el("button", { type: "button", classe: "fantasma pequeno", title: "A fonte diz outra coisa",
              ao_clicar: () => conferirFonte(caso, x.id, "divergente") }, "✗ Diverge")) : null));
    }))));
  partes.push(el("h2", {}, "Documentos do cliente"), lista(r.documentos_cliente, (d) => `${d.codigo}: ${d.situacao} — ${d.por_que}`));
  partes.push(el("h2", {}, "Perguntas ao cliente"), lista(r.perguntas_ao_cliente, (q) => q));
  partes.push(el("h2", {}, "O que pesquisar"), lista(r.o_que_pesquisar, (p) => `${p.tema} (${p.onde}): ${p.consulta_sugerida} — ${p.por_que}`));
  partes.push(el("h2", {}, "Riscos"), lista(r.riscos, (x) => `[${x.gravidade}] ${x.descricao}`));
  partes.push(el("h2", {}, "Alertas"), lista(r.alertas, (x) => `[${x.gravidade}] ${x.tipo}: ${x.mensagem}`));
  partes.push(el("h2", {}, "Limitações"), lista(r.limitacoes, (x) => x));
  return partes;
}

// ------------------------------------------------------------------ revisão do advogado (sessão 11, módulo 4)
async function conferirFonte(caso, codigo, decisao) {
  const corpo = { decisao };
  if (decisao === "verificada") {
    const url = prompt("Link oficial onde você conferiu o artigo (vazio = o link do catálogo de fontes):", "");
    if (url === null) return;
    if (url.trim()) corpo.url = url.trim();
  } else {
    const nota = prompt("O que diverge na fonte?");
    if (nota === null) return;
    corpo.nota = nota;
  }
  try {
    await api("POST", `/api/casos/${encodeURIComponent(caso.id)}/afirmacoes/${encodeURIComponent(codigo)}/conferencia`, corpo);
    await telaCaso(caso.id);
  } catch (e) { document.getElementById("tela").prepend(erro(e)); }
}

function blocoRevisao(c) {
  if (!EU || EU.papel !== "advogado") return null;
  const caminho = `/api/casos/${encodeURIComponent(c.id)}`;
  const decidir = async (botao, rota, corpo) => {
    botao.disabled = true;
    try { await api("POST", `${caminho}/revisao/${rota}`, corpo); await telaCaso(c.id); }
    catch (e) { botao.disabled = false; document.getElementById("tela").prepend(erro(e)); }
  };
  if (c.envio) {
    return el("div", { classe: "cartao" }, el("h3", {}, "Mensagem enviada ao cliente"),
      el("p", { classe: "apagado pequeno" }, `em ${data(c.envio.enviado_em)} — está no portal do cliente`),
      el("div", { classe: "mensagem" }, c.envio.mensagem));
  }
  if (c.status === "aprovado") {
    const caixa = el("div", { classe: "cartao" }, el("p", { classe: "apagado pequeno" }, "Montando o rascunho da mensagem…"));
    api("GET", `${caminho}/mensagem-rascunho`).then((d) => {
      const texto = el("textarea", { rows: 14, "aria-label": "Mensagem ao cliente" });
      texto.value = d.mensagem;
      const enviar = el("button", { type: "button", ao_clicar: async () => {
        if (!confirm("Enviar esta mensagem ao cliente? Ela fica no portal dele, e ele recebe um aviso por e-mail.")) return;
        enviar.disabled = true;
        try { await api("POST", `${caminho}/enviar`, { texto: texto.value }); await telaCaso(c.id); }
        catch (e) { enviar.disabled = false; caixa.append(erro(e)); }
      } }, "Enviar ao cliente");
      caixa.replaceChildren(el("h3", {}, "Mensagem ao cliente"), el("p", { classe: "aviso-area" }, d.aviso), texto,
        el("p", {}, enviar));
    }).catch((e) => caixa.replaceChildren(erro(e)));
    return caixa;
  }
  if (c.status !== "em_revisao" || !c.analise || !c.analise.resposta) return null;
  const r = c.analise.resposta;
  const pendentes = (c.analise.afirmacoes || []).filter((x) => x.verificacao !== "verificada").length;
  const resumo = el("textarea", { rows: 5, "aria-label": "Resumo dos fatos" });
  resumo.value = r.resumo_dos_fatos || "";
  const fazer = el("textarea", { rows: 6, "aria-label": "O que fazer" });
  fazer.value = r.o_que_fazer || "";
  const aprovar = el("button", { type: "button", disabled: pendentes > 0, ao_clicar: () => decidir(aprovar, "aprovar",
    { edicoes: { resumo_dos_fatos: resumo.value, o_que_fazer: fazer.value } }) }, "Aprovar a análise");
  const corrigir = el("button", { type: "button", classe: "fantasma", ao_clicar: () => {
    const notas = prompt("O que a IA deve corrigir? (as notas vão para a IA: os nomes do caso viram marcadores e CPF, " +
                         "e-mail ou telefone são removidos)");
    if (notas) decidir(corrigir, "corrigir", { texto: notas });
  } }, "Pedir correção à IA");
  const recusar = el("button", { type: "button", classe: "fantasma", ao_clicar: () => {
    const motivo = prompt("Por que o escritório não vai atuar neste caso?");
    if (motivo) decidir(recusar, "recusar", { texto: motivo });
  } }, "Recusar o caso");
  return el("div", { classe: "cartao" }, el("h3", {}, "Revisão"),
    el("p", { classe: pendentes ? "aviso-area" : "apagado pequeno" }, pendentes
      ? `${pendentes} afirmação(ões) ainda sem fonte conferida: confira cada uma na tabela "Afirmações e fontes" (✓ Conferi / ✗ Diverge). Só dá para aprovar com todas conferidas.`
      : "Todas as fontes foram conferidas. Edite o texto se precisar e aprove."),
    el("label", {}, "Resumo dos fatos", resumo), el("label", {}, "O que fazer", fazer),
    el("p", { classe: "apagado pequeno" }, "O texto editado é o que vale; o original da IA fica guardado."),
    el("div", { classe: "botoes" }, aprovar, corrigir, recusar));
}

function blocoProximas(caso) {
  if (!caso.proximas.length) return el("p", { classe: "apagado pequeno" }, "Você não tem mudança de status disponível neste caso.");
  return el("div", { classe: "botoes" }, caso.proximas.map((p) => el("button", { type: "button", classe: "fantasma", title: p.descricao,
    ao_clicar: async () => {
      let motivo = null;
      if (p.exige_motivo) { motivo = prompt(`Motivo para "${STATUS[p.para] || p.para}":`); if (!motivo) return; }
      try { await api("POST", `/api/casos/${caso.id}/status`, { para: p.para, motivo }); await telaCaso(caso.id); }
      catch (e) { document.getElementById("tela").prepend(erro(e)); }
    } }, `→ ${STATUS[p.para] || p.para}`)));
}

function blocoTriagem(c) {
  const t = c.triagem || {};
  const partes = [];
  const cli = t.cliente || {};
  const podeMarcar = ["admin", "advogado"].includes(EU.papel);
  partes.push(el("p", {}, el("strong", {}, "Identidade do cliente: "),
    cli.identidade_conferida_em ? `✓ conferida em ${data(cli.identidade_conferida_em)}` : "◌ ainda não conferida (o CPF do portal é só declaração)",
    !cli.identidade_conferida_em && podeMarcar && cli.id ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
      if (!confirm("Confirma que conferiu a identidade do cliente (documento com foto contra o cadastro)?")) return;
      try { await api("POST", `/api/clientes/${encodeURIComponent(cli.id)}/identidade`); await telaCaso(c.id); }
      catch (e) { document.getElementById("tela").prepend(erro(e)); }
    } }, "Marcar identidade conferida") : null));
  if (t.ranking) {
    partes.push(el("p", {}, el("strong", {}, "Área pela triagem automática: "), t.ranking.length ? `${AREAS[t.ranking[0].area] || t.ranking[0].area}` : "nenhuma",
      ` — ${t.confianca_motivo}`, t.area_sugerida_cliente ? ` · o cliente sugeriu: ${AREAS[t.area_sugerida_cliente] || t.area_sugerida_cliente}` : ""));
    if (t.ranking.length) partes.push(el("ul", { classe: "pequeno" }, t.ranking.slice(0, 4).map((r) =>
      el("li", {}, `${AREAS[r.area] || r.area}: ${r.palavras.join(", ")}`))));
    const u = t.urgencia || {};
    partes.push(el("p", {}, el("strong", {}, "Urgência: "), seloUrgencia(u.nivel || "nenhuma"),
      u.conferir_data ? " — conferir a data na calculadora" : ""), u.explicacao?.length ? lista(u.explicacao, (x) => x) : null);
    const env = t.envolvidos || {};
    partes.push(el("p", { classe: "apagado pequeno" }, `Pessoas e empresas listadas pelo cliente: ${env.pessoa || 0} pessoa(s), `,
      `${env.empresa || 0} empresa(s). Catálogo ${t.versao_catalogo}.`));
    if (t.nomes_nao_achados?.length) partes.push(el("p", { classe: "pequeno", role: "status" },
      "◌ Nomes listados que não apareceram no relato (escritos de outro jeito?): ", t.nomes_nao_achados.join(", ")));
  }
  partes.push(el("p", {}, el("strong", {}, "Relato com marcadores: "),
    t.pseudonimizacao_conferida_em ? `✓ conferido em ${data(t.pseudonimizacao_conferida_em)}`
      : "◌ ainda não conferido — nome que o cliente não listou e dado de saúde ficam no texto; a análise automática só lê depois da conferência",
    !t.pseudonimizacao_conferida_em && podeMarcar ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
      if (!confirm("Leu o relato com marcadores abaixo e confirma que não sobrou dado pessoal (nome, endereço, saúde)?")) return;
      try { await api("POST", `/api/casos/${encodeURIComponent(c.id)}/pseudonimizacao`); await telaCaso(c.id); }
      catch (e) { document.getElementById("tela").prepend(erro(e)); }
    } }, "Conferi o relato") : null));
  if (t.servico) partes.push(el("p", {}, el("strong", {}, "Serviço escolhido pelo cliente: "), t.servico.titulo,
    ` (área ${AREAS[t.servico.area] || t.servico.area})`));
  if (t.area_a_confirmar) partes.push(el("p", { classe: "aviso-area", role: "status" },
    "◌ O classificador não confirmou a área do serviço", t.area_classificada ? ` (apontou ${AREAS[t.area_classificada] || t.area_classificada})` : "",
    ". Confirme a área ou troque abaixo.", podeMarcar ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
      try { await api("POST", `/api/casos/${encodeURIComponent(c.id)}/area/confirmar`); await telaCaso(c.id); }
      catch (e) { document.getElementById("tela").prepend(erro(e)); }
    } }, `Confirmar a área: ${AREAS[c.area] || c.area}`) : null));
  if ((c.status === "triagem" || c.status === "aguardando_documentos") && podeMarcar) {
    const sel = el("select", { required: true, "aria-label": "Área" }, el("option", { value: "" }, "escolha a área"),
      Object.entries(AREAS).map(([cod, nome]) => el("option", { value: cod }, nome)));
    const motivo = el("input", { required: true, maxlength: "1000", placeholder: "por quê (fica no histórico)" });
    const trocar = c.status === "aguardando_documentos";
    const f = el("form", { classe: "linha largo" }, el("label", {}, trocar ? "Trocar a área" : "Definir a área", sel), el("label", {}, "Motivo", motivo),
      el("button", { type: "submit" }, trocar ? "Trocar a área (os pendentes da área antiga saem dispensados)" : "Definir e gerar a lista de documentos"));
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const botao = f.querySelector("button[type=submit]");
      if (botao.disabled) return;
      botao.disabled = true;
      try { await api("PUT", `/api/casos/${c.id}/area`, { area: sel.value, motivo: motivo.value }); await telaCaso(c.id); }
      catch (e) { botao.disabled = false; f.prepend(erro(e)); }
    });
    partes.push(trocar ? el("details", {}, el("summary", {}, "Trocar a área do caso"), f) : f);
  }
  return el("div", { classe: "cartao" }, partes);
}

// sessão 30: a mensagem sai pelo WhatsApp de quem está atendendo; o sistema só monta o texto e abre o link oficial (wa.me)
function blocoContato(c) {
  const caixa = el("div", { classe: "cartao" });
  const inicio = () => caixa.replaceChildren(el("p", {}, "O nome e o telefone do cliente só aparecem quando você pede, e o pedido fica registrado."),
    botaoAcao("Ver o contato do cliente", async () => { desenhar(await api("POST", `/api/casos/${encodeURIComponent(c.id)}/contato`)); return false; }, null));
  const desenhar = (d) => {
    const dados = el("p", {}, el("strong", {}, d.nome), d.telefone ? ` · ${d.telefone}` : " · sem telefone no cadastro");
    if (!d.whatsapp) {
      return caixa.replaceChildren(dados, el("p", { classe: "aviso-area" }, d.telefone
        ? "Este telefone não serve para o link do WhatsApp: falta o DDD, ou há número a mais ou a menos."
        : "Sem telefone no cadastro, não há como abrir o WhatsApp."));
    }
    const texto = el("textarea", { rows: "6", maxlength: "1000" });
    const abrir = el("a", { classe: "botao", target: "_blank", rel: "noopener noreferrer" }, "Abrir no WhatsApp");
    const ligar = () => { abrir.href = `https://wa.me/${d.whatsapp}?text=${encodeURIComponent(texto.value)}`; };
    const qual = el("select", {}, d.mensagens.map((m) => el("option", { value: m.codigo }, m.titulo)));
    const usar = () => { texto.value = d.mensagens.find((m) => m.codigo === qual.value).texto; ligar(); };
    qual.addEventListener("change", usar);
    texto.addEventListener("input", ligar);
    usar();
    caixa.replaceChildren(dados, el("div", { classe: "contato" }, campo("Mensagem", qual), campo("Texto, para você conferir e mudar", texto,
      "Não escreva detalhes do caso: a mensagem passa pelo WhatsApp e fica no celular do cliente."),
      el("div", { classe: "botoes" }, abrir), el("p", { classe: "apagado pequeno" }, "O WhatsApp abre com o texto pronto, e nada é enviado sozinho. O sistema não guarda a conversa.")));
    qual.focus();
  };
  inicio();
  return caixa;
}

const CONFERE = { confere: "✓ CPF/CNPJ do cadastro", nao_confere: "⚠ número diferente do cadastro (pode ser de outra pessoa do caso)",
                  nao_achado: "◌ número não achado na leitura", nao_se_aplica: "" };
const ST_ITEM = { pendente: "falta", recebido: "recebido — conferir", em_ocr: "lendo", validado: "✓ validado", recusado: "recusado",
                  dispensado: "dispensado" };

async function verDocumento(casoId, d, alvo) {
  try {
    const blob = await baixarBlob(`/api/casos/${encodeURIComponent(casoId)}/documentos/${encodeURIComponent(d.id)}/arquivo`);
    if (d.tipo === "application/pdf") {
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: "documento.pdf" });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      return;
    }
    const leitor = new FileReader();      // data: (a política de segurança da página não aceita blob: em imagem)
    leitor.onload = () => alvo.replaceChildren(el("img", { src: leitor.result, alt: "Documento enviado pelo cliente", classe: "documento-img" }));
    leitor.readAsDataURL(blob);
  } catch (e) { alvo.replaceChildren(erro(e)); }
}

function blocoColeta(c) {
  const k = c.coleta || { checklist: [], documentos: [] };
  const conferir = ["admin", "advogado", "assistente"].includes(EU.papel);
  const decidir = async (item, decisao, documento_id) => {
    let motivo = null;
    if (decisao !== "validar") {
      motivo = prompt(decisao === "recusar" ? "Motivo da recusa (vai para o cliente):" : "Motivo da dispensa:");
      if (!motivo) return;
    }
    try { await api("POST", `/api/casos/${encodeURIComponent(c.id)}/checklist/${encodeURIComponent(item)}`, { decisao, motivo, documento_id });
      await telaCaso(c.id); }
    catch (e) { document.getElementById("tela").prepend(erro(e)); }
  };
  const tabela = k.checklist.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Documento"), el("th", {}, ""),
    el("th", {}, "Situação"), el("th", {}, "Arquivos"), el("th", {}, ""))),
    el("tbody", {}, k.checklist.map((i) => el("tr", {}, el("td", {}, i.nome), el("td", { classe: "pequeno" }, i.obrigatorio ? "obrigatório" : "ajuda"),
      el("td", { classe: "pequeno" }, ST_ITEM[i.status] || i.status, i.motivo ? ` — ${i.motivo}` : ""),
      el("td", {}, String(i.documentos.length)),
      el("td", {}, conferir && ["recebido", "recusado", "pendente"].includes(i.status) ? el("div", { classe: "botoes" },
        i.documentos.length ? el("button", { type: "button", classe: "pequeno", ao_clicar: () => decidir(i.codigo, "validar") }, "Validar") : null,
        i.status !== "recusado" && i.documentos.length ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: () => decidir(i.codigo, "recusar") }, "Recusar") : null,
        EU.papel === "advogado" ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: () => decidir(i.codigo, "dispensar") }, "Dispensar") : null) : null)))))
    : el("p", { classe: "apagado" }, "Sem checklist (o caso ainda não tem área).");
  const nomeItem = Object.fromEntries(k.checklist.map((i) => [i.codigo, i.nome]));
  const docs = k.documentos.map((d) => {
    const visor = el("div");
    const colocar = !d.item && conferir && k.checklist.length ? (() => {
      const sel = el("select", { "aria-label": "Item do checklist" }, k.checklist.filter((i) => !["validado", "dispensado"].includes(i.status))
        .map((i) => el("option", { value: i.codigo, selected: d.identificado?.codigo === i.codigo }, i.nome)));
      return el("p", { classe: "pequeno" }, "Sem item: ", sel, " ",
        el("button", { type: "button", classe: "pequeno", ao_clicar: () => decidir(sel.value, "validar", d.id) }, "Pôr neste item e validar"));
    })() : null;
    return el("div", { classe: "cartao documento" },
      el("p", {}, el("strong", {}, d.item ? nomeItem[d.item] || d.item : "Sem item"), " · ", d.tipo === "application/pdf" ? "PDF" : "foto",
        ` · ${Math.max(1, Math.round(d.tamanho / 1024))} KB · enviado em ${data(d.enviado_em)}`),
      el("p", { classe: "pequeno" },
        d.identificado ? `O sistema leu como: ${d.identificado.nome} (confiança ${d.identificado.confianca})` :
          d.ocr === "falhou" ? "◌ não foi possível ler o texto (confira pela imagem)" : "◌ tipo não identificado",
        CONFERE[d.documento_confere] ? ` · ${CONFERE[d.documento_confere]}` : ""),
      colocar,
      d.texto ? el("details", {}, el("summary", {}, `Texto lido${d.paginas > 1 ? ` (${d.paginas} páginas)` : ""}`), el("pre", { classe: "texto-lido" }, d.texto)) : null,
      el("p", {}, el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: () => verDocumento(c.id, d, visor) },
        d.tipo === "application/pdf" ? "Baixar o PDF" : "Ver a foto")),
      visor);
  });
  return el("div", {}, tabela, docs.length ? el("h3", {}, "Arquivos enviados") : null, docs,
    docs.length ? null : el("p", { classe: "apagado pequeno" }, "Nenhum arquivo enviado ainda."));
}

// ------------------------------------------------------------------ prazos e cálculos (sessão 13, módulo 5)
// sessão 14: quem conferiu a afirmação (o MCP "leis" confere o trecho citado no texto da lei)
const SELO_VERIFICACAO = { verificada: "✓ verificada", pendente: "◌ pendente", divergente: "✗ divergente" };
const QUEM_CONFERIU = { mcp_leis: "conferida no MCP \"leis\"", advogado: "conferida pelo advogado",
  base_advocacia_aberta: "conferida na base local", datajud: "conferida no DataJud" };
const SITUACAO_PRAZO = { urgente: "⚠ urgente (menos de 5 dias úteis)", vencido: "✕ vencido", no_prazo: "✓ no prazo" };
const dataBr = (iso) => (iso ? iso.slice(0, 10).split("-").reverse().join("/") : "—");
const ROTULO_EVENTO = { diario: "Data da disponibilização no Diário", portal: "Data do envio pelo sistema",
                        ato: "Data da intimação ou ciência" };

function campo(rotulo, entrada, dica) {
  return el("label", {}, rotulo, entrada, dica ? el("span", { classe: "apagado pequeno" }, dica) : null);
}

function escolha(nome, itens, padrao, vazio) {
  const s = el("select", { name: nome }, vazio ? el("option", { value: "" }, vazio) : null,
    itens.map((x) => el("option", { value: x.codigo, selected: x.codigo === padrao }, x.nome)));
  return s;
}

function memoriaPrazo(p) {
  return el("details", {}, el("summary", {}, "Memória de cálculo (dia a dia)"),
    el("table", { classe: "memoria" }, el("thead", {}, el("tr", {}, el("th", {}, "Data"), el("th", {}, "Dia"), el("th", {}, "O que conta"))),
      el("tbody", {}, p.memoria.map((m) => el("tr", { classe: m.conta ? "" : "apagado" },
        el("td", {}, dataBr(m.data)), el("td", {}, m.dia_semana), el("td", {}, m.texto))))),
    el("p", { classe: "pequeno" }, el("strong", {}, "Regras: "), p.bases.join(" · ")),
    p.alertas.map((a) => el("p", { classe: "aviso-area pequeno" }, "⚠ ", a)));
}

function cartaoPrazo(p, aberto) {
  return el("div", { classe: "cartao" },
    el("p", {}, el("strong", {}, p.descricao || `Prazo de ${p.dias} dia(s)`), " — vence em ",
      el("strong", {}, `${dataBr(p.vencimento)} (${p.vencimento_dia_semana})`), " ",
      el("span", { classe: `selo ${p.situacao}` }, SITUACAO_PRAZO[p.situacao] || p.situacao),
      p.situacao !== "vencido" ? el("span", { classe: "apagado pequeno" }, ` · ${p.dias_uteis_restantes} dia(s) útil(eis) até lá`) : null),
    p.cumprido_em ? el("p", { classe: "ok pequeno" }, `Cumprido em ${horaDaqui(p.cumprido_em)}.`) : null,
    el("p", { classe: "apagado pequeno" }, `${p.rito_nome} · ${p.evento_nome} · ${p.dias_contados} dia(s) · começa a contar em ${dataBr(p.inicio)}`,
      p.por ? ` · calculado por ${p.por}` : "", ` em ${data(p.calculado_em)}`),
    (() => { const m = memoriaPrazo(p); if (aberto) m.open = true; return m; })());
}

function cartaoCorrecao(k, aberto) {
  const det = el("details", {}, el("summary", {}, "Memória de cálculo (mês a mês)"),
    el("table", { classe: "memoria" },
      el("thead", {}, el("tr", {}, ["Mês", "Regra", "Correção", "Juros do mês", "Fator acumulado", "Juros acumulados"].map((x) => el("th", {}, x)))),
      el("tbody", {}, k.memoria.map((m) => el("tr", {}, el("td", {}, m.mes), el("td", {}, m.regra), el("td", {}, m.correcao),
        el("td", {}, m.juros_mes), el("td", {}, m.fator_acumulado), el("td", {}, m.juros_acumulados))))),
    el("p", { classe: "pequeno" }, "Séries do Banco Central (SGS): ", k.series.map((x) => `${x.nome} (${x.codigo_sgs})`).join(", ") || "—"),
    k.alertas.map((a) => el("p", { classe: "aviso-area pequeno" }, "⚠ ", a)));
  if (aberto) det.open = true;
  const real = (v) => Number(v).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  return el("div", { classe: "cartao" },
    el("p", {}, el("strong", {}, k.descricao || "Correção e juros"), ": ", real(k.valor), " → ", el("strong", {}, real(k.total)),
      el("span", { classe: "apagado pequeno" }, ` (corrigido ${real(k.valor_corrigido)} + juros ${real(k.juros)}, ${k.juros_percentual})`)),
    el("p", { classe: "apagado pequeno" }, `${k.regime_nome} · de ${dataBr(k.data_inicial)} a ${dataBr(k.data_final)} · ${k.meses} mês(es) · fator ${k.fator}`,
      k.por ? ` · calculado por ${k.por}` : "", ` em ${data(k.calculado_em)}`),
    det);
}

function blocoCalculos(c) {
  const caixa = el("div", {}, el("p", { classe: "apagado pequeno" }, "Carregando a calculadora…"));
  const base = `/api/casos/${encodeURIComponent(c.id)}/calculos`;
  let novo = null;      // o último calculado aparece com a memória aberta
  const desenhar = async () => {
    let op, lista;
    try { [op, lista] = await Promise.all([api("GET", `${base}/opcoes`), api("GET", base)]); }
    catch (e) { return caixa.replaceChildren(erro(e)); }
    // ---- prazo
    const rito = escolha("rito", op.ritos, op.rito_padrao);
    const evento = escolha("evento", op.eventos, op.evento_padrao);
    const dataEvento = el("input", { type: "date", required: true, name: "data_evento" });
    const rotuloData = campo(ROTULO_EVENTO[op.evento_padrao], dataEvento);
    const ciencia = campo("Data da ciência (se a intimação foi aberta)", el("input", { type: "date", name: "data_ciencia" }),
      "sem ciência, vale o 10º dia corrido depois do envio (Lei 11.419/2006, art. 5º, § 3º)");
    const excecao = campo("Exceção da lei (só processo penal)", escolha("excecao_cpp", op.excecoes_cpp, "", "nenhuma: o prazo fica suspenso no recesso"));
    const ajustar = () => {
      rotuloData.firstChild.textContent = ROTULO_EVENTO[evento.value];
      ciencia.hidden = evento.value !== "portal";
      excecao.hidden = rito.value !== "cpp";
    };
    rito.addEventListener("change", ajustar); evento.addEventListener("change", ajustar);
    const fPrazo = el("form", { classe: "linha largo" },
      campo("Rito", rito), campo("A partir de", evento), rotuloData, ciencia,
      campo("Prazo em dias", el("input", { type: "number", name: "dias", min: "1", max: "365", required: true })),
      el("label", { classe: "marcar" }, el("input", { type: "checkbox", name: "em_dobro" }), " Prazo em dobro (Fazenda, MP, Defensoria…)"),
      excecao,
      campo("Descrição (opcional)", el("input", { type: "text", name: "descricao", maxlength: "200", placeholder: "ex.: contestação" })),
      el("p", { classe: "apagado pequeno" }, "A suspensão de 20/12 a 20/01 entra sempre (CPC, art. 220; CLT, art. 775-A; CPP, art. 798-A) e não se desliga."),
      el("button", { type: "submit" }, "Calcular o prazo"));
    ajustar();
    fPrazo.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const f = new FormData(fPrazo);
      const corpo = { rito: f.get("rito"), evento: f.get("evento"), data_evento: f.get("data_evento"),
                      dias: Number(f.get("dias")), em_dobro: f.get("em_dobro") === "on",
                      descricao: f.get("descricao") || null };
      if (corpo.evento === "portal" && f.get("data_ciencia")) corpo.data_ciencia = f.get("data_ciencia");
      if (corpo.rito === "cpp" && f.get("excecao_cpp")) corpo.excecao_cpp = f.get("excecao_cpp");
      try { novo = (await api("POST", `${base}/prazo`, corpo)).id; await desenhar(); }
      catch (e) { fPrazo.append(erro(e)); }
    });
    // ---- correção
    const regime = escolha("regime", op.regimes, op.regime_padrao);
    const ajuizamento = campo("Data do ajuizamento (trabalhista)", el("input", { type: "date", name: "data_ajuizamento" }));
    const ajustarRegime = () => { ajuizamento.hidden = regime.value !== "trabalhista"; };
    regime.addEventListener("change", ajustarRegime);
    const fCorr = el("form", { classe: "linha largo" },
      campo("Valor (R$)", el("input", { type: "text", inputmode: "decimal", name: "valor", required: true, placeholder: "1.234,56" })),
      campo("Data inicial (do débito)", el("input", { type: "date", name: "data_inicial", required: true })),
      campo("Data final (do cálculo)", el("input", { type: "date", name: "data_final", required: true })),
      campo("Regime", regime, "o padrão vem da área do caso; vale o índice do contrato ou da decisão, se houver"),
      ajuizamento,
      campo("Início dos juros (opcional)", el("input", { type: "date", name: "data_juros" }), "ex.: a citação; sem data, os juros contam desde a data inicial"),
      campo("Descrição (opcional)", el("input", { type: "text", name: "descricao", maxlength: "200" })),
      el("button", { type: "submit" }, "Calcular a correção"));
    ajustarRegime();
    fCorr.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const f = new FormData(fCorr);
      const valor = String(f.get("valor")).trim().replace(/\./g, "").replace(",", ".");
      const corpo = { valor, data_inicial: f.get("data_inicial"), data_final: f.get("data_final"),
                      regime: f.get("regime"), descricao: f.get("descricao") || null };
      if (f.get("data_juros")) corpo.data_juros = f.get("data_juros");
      if (corpo.regime === "trabalhista" && f.get("data_ajuizamento")) corpo.data_ajuizamento = f.get("data_ajuizamento");
      try { novo = (await api("POST", `${base}/correcao`, corpo)).id; await desenhar(); }
      catch (e) { fCorr.append(erro(e)); }
    });
    caixa.replaceChildren(...[        // replaceChildren não achata listas (escreveria "[object HTMLDivElement]")
      el("p", { classe: "apagado pequeno" }, "Feriados nacionais da BrasilAPI e índices do Banco Central (o pedido leva só o ano ou o " +
        "código da série). Cada cálculo fica guardado no caso, com a memória, para o advogado conferir."),
      el("div", { classe: "duas-colunas" },
        el("div", { classe: "cartao calc" }, el("h3", {}, "Prazo"), fPrazo),
        el("div", { classe: "cartao calc" }, el("h3", {}, "Correção monetária e juros"), fCorr)),
      el("h3", {}, `Prazos calculados (${lista.prazos.length})`),
      lista.prazos.length ? lista.prazos.map((p) => cartaoPrazo(p, p.id === novo)) : el("p", { classe: "apagado" }, "Nenhum ainda."),
      el("h3", {}, `Correções calculadas (${lista.correcoes.length})`),
      lista.correcoes.length ? lista.correcoes.map((k) => cartaoCorrecao(k, k.id === novo)) : el("p", { classe: "apagado" }, "Nenhuma ainda.")].flat());
  };
  desenhar();
  return caixa;
}

// ------------------------------------------------------------------ processos do caso no DataJud (sessão 15, módulo 7)
const SELO_PROCESSO = { aguardando: "aguardando", encontrado: "encontrado", nao_encontrado: "não encontrado",
                        sigiloso: "sigiloso", falhou: "falhou" };

function cartaoProcesso(p, base, redesenhar) {
  const r = p.resumo;
  const url = `${base}/${encodeURIComponent(p.id)}`;
  const acao = (rotulo, fazer) => el("button", { type: "button", classe: "fantasma", ao_clicar: async (ev) => {
    const b = ev.currentTarget;
    b.disabled = true;
    try { if (await fazer() !== false) await redesenhar(); else b.disabled = false; }
    catch (e) { b.disabled = false; b.after(erro(e)); }
  } }, rotulo);
  const andamentos = r ? el("details", {},
    el("summary", {}, `Andamentos (${r.andamentos.length}${r.total_andamentos > r.andamentos.length ? ` de ${r.total_andamentos}` : ""})`),
    el("table", { classe: "memoria" }, el("thead", {}, el("tr", {}, el("th", {}, "Data"), el("th", {}, "Andamento"), el("th", {}, "Grau"))),
      el("tbody", {}, r.andamentos.map((a) => el("tr", {},
        el("td", {}, `${dataBr(a.data)} ${a.data.slice(11, 16)}`),
        el("td", {}, a.nome, a.complementos.length ? el("span", { classe: "apagado pequeno" }, ` (${a.complementos.join("; ")})`) : null),
        el("td", {}, a.grau || "—")))))) : null;
  return el("div", { classe: "cartao" },
    el("p", {}, el("strong", {}, p.numero), ` · ${p.tribunal} (${p.segmento}) `,
      el("span", { classe: `selo ${p.situacao}` }, SELO_PROCESSO[p.situacao] || p.situacao),
      p.alertas_nao_vistos ? [" ", el("span", { classe: "selo novo" }, `🔔 ${p.alertas_nao_vistos} alerta(s)`)] : null,
      p.ativo ? null : [" ", el("span", { classe: "selo" }, "não acompanhado")]),
    el("p", { classe: "apagado pequeno" }, p.situacao_texto, p.erro ? `: ${p.erro}` : "", p.na_fila ? " · consulta na fila" : "",
      ` · última consulta: ${data(p.ultima_em)}`, p.proxima_em && !p.na_fila ? ` · próxima: ${data(p.proxima_em)}` : "",
      p.por ? ` · cadastrado por ${p.por}` : ""),
    r ? el("ul", { classe: "pequeno" }, r.instancias.map((i) => el("li", {},
      [i.grau, i.classe, i.orgao_julgador, i.sistema].filter(Boolean).join(" · "),
      i.ajuizado_em ? ` · ajuizado em ${dataBr(i.ajuizado_em)}` : ""))) : null,
    r && r.assuntos.length ? el("p", { classe: "pequeno" }, el("strong", {}, "Assuntos: "), r.assuntos.join("; ")) : null,
    r && p.situacao !== "encontrado" ? el("p", { classe: "apagado pequeno" }, `Resultado guardado de ${data(p.resultado_em)}.`) : null,
    andamentos,
    el("p", {},
      p.alertas_nao_vistos ? acao("Marcar como visto", () => api("POST", `${url}/visto`)) : null, " ",
      acao("Consultar agora", () => api("POST", `${url}/consultar`)), " ",
      acao(p.ativo ? "Parar de acompanhar" : "Voltar a acompanhar", () => api("POST", `${url}/acompanhar`, { ativo: !p.ativo })), " ",
      acao("Remover", () => (confirm("Remover este processo do caso? O número, o resultado e os alertas guardados são apagados.")
        ? api("DELETE", url) : false))));
}

function blocoProcessos(c) {
  const caixa = el("div", {}, el("p", { classe: "apagado pequeno" }, "Carregando os processos…"));
  const base = `/api/casos/${encodeURIComponent(c.id)}/processos`;
  const desenhar = async () => {
    let d;
    try { d = await api("GET", base); } catch (e) { return caixa.replaceChildren(erro(e)); }
    const numero = el("input", { type: "text", name: "numero", required: true, minlength: "20", maxlength: "40",
                                 autocomplete: "off", placeholder: "0000000-00.0000.0.00.0000" });
    const f = el("form", { classe: "linha" },
      campo("Número do processo (padrão CNJ)", numero, "os dígitos são conferidos aqui; para o DataJud vai só o número"),
      el("button", { type: "submit" }, "Acompanhar este processo"));
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try { await api("POST", base, { numero: numero.value }); await desenhar(); } catch (e) { f.append(erro(e)); }
    });
    caixa.replaceChildren(...[        // replaceChildren não achata listas
      el("p", { classe: d.datajud.ligado ? "apagado pequeno" : "aviso-area pequeno" }, d.datajud.explicacao),
      el("p", { classe: "apagado pequeno" }, "Só a equipe vê esta parte. A consulta é automática, uma vez por dia; andamento " +
        "novo vira alerta aqui e na lista de casos. Justiça Estadual, Federal e do Trabalho, STJ e TST."),
      d.alertas.map((a) => el("p", { classe: "aviso-area", role: "status" }, "🔔 ", a.mensagem,
        el("span", { classe: "apagado pequeno" }, ` · ${data(a.criado_em)}`))),
      f,
      d.processos.length ? d.processos.map((p) => cartaoProcesso(p, base, desenhar))
        : el("p", { classe: "apagado" }, "Nenhum processo cadastrado."),
    ].flat());
  };
  desenhar();
  return caixa;
}

// ------------------------------------------------------------------ certidões e leis citadas (sessão 19, módulo 7 parte 2)
const SELO_CERTIDAO = { valida: ["verificada", "válida"], vence_em_breve: ["atencao", "vence em breve"],
                        vencida: ["urgente", "vencida"], trocada: ["", "trocada / sem uso"] };
const SELO_LEI = { aguardando: ["", "aguardando"], confere: ["verificada", "confere"], problema: ["urgente", "problema"],
                   nao_conferivel: ["pendente", "conferir à mão"], falhou: ["falhou", "falhou"] };

function botaoAcao(rotulo, fazer, redesenhar) {
  return el("button", { type: "button", classe: "fantasma", ao_clicar: async (ev) => {
    const b = ev.currentTarget;
    b.disabled = true;
    try { if (await fazer() !== false) await redesenhar(); else b.disabled = false; }
    catch (e) { b.disabled = false; b.after(erro(e)); }
  } }, rotulo);
}

function avisosNaoVistos(alertas, cid, redesenhar) {
  return alertas.map((a) => el("p", { classe: "aviso-area", role: "status" }, "🔔 ", a.mensagem,
    el("span", { classe: "apagado pequeno" }, ` · ${data(a.criado_em)} `),
    botaoAcao("Marcar como visto", () => api("POST", `/api/casos/${encodeURIComponent(cid)}/alertas/${encodeURIComponent(a.id)}/visto`),
              redesenhar)));
}

function formCertidao(d, base, desenhar, substitui) {
  const tipo = escolha("fonte_id", d.tipos.map((t) => ({ codigo: t.id, nome: t.nome })),
                       substitui ? substitui.tipo : null, substitui ? null : "escolha o tipo");
  tipo.required = true;
  const resultado = escolha("resultado", [{ codigo: "negativa", nome: "negativa" }, { codigo: "positiva", nome: "positiva" },
    { codigo: "positiva_com_efeito_de_negativa", nome: "positiva com efeito de negativa" }], "negativa");
  const emitida = el("input", { type: "date", name: "emitida_em", required: true });
  const valida = el("input", { type: "date", name: "valida_ate", required: true });
  const sobre = el("input", { type: "text", name: "sobre", maxlength: "120", autocomplete: "off",
                              value: substitui && substitui.sobre ? substitui.sobre : null, placeholder: "ex.: vendedor do imóvel" });
  const f = el("form", { classe: "linha" },
    campo("Tipo", tipo), campo("Resultado", resultado), campo("Emitida em", emitida),
    campo("Válida até", valida, "a data que vem impressa na certidão"),
    campo("De quem é (opcional)", sobre, "fica cifrado; não vai no alerta nem no e-mail"),
    el("button", { type: "submit" }, substitui ? "Registrar a nova no lugar desta" : "Acompanhar esta certidão"));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("POST", base, { fonte_id: tipo.value, resultado: resultado.value, emitida_em: emitida.value,
                                valida_ate: valida.value, sobre: sobre.value || null, substitui: substitui ? substitui.id : null });
      await desenhar();
    } catch (e) { f.append(erro(e)); }
  });
  return f;
}

function cartaoCertidao(x, d, base, desenhar) {
  const url = `${base}/${encodeURIComponent(x.id)}`;
  const [classe, rotulo] = SELO_CERTIDAO[x.estado] || ["", x.estado];
  const prazo = x.estado === "vencida" ? ` · venceu há ${-x.dias_para_vencer} dia(s)`
    : x.ativa ? ` · faltam ${x.dias_para_vencer} dia(s)` : "";
  const trocar = el("details", {}, el("summary", {}, "Renovar (registrar a nova no lugar desta)"), formCertidao(d, base, desenhar, x));
  return el("div", { classe: "cartao" },
    el("p", {}, el("strong", {}, x.nome), " ", el("span", { classe: `selo ${classe}` }, rotulo)),
    el("p", { classe: "pequeno" }, `Resultado: ${x.resultado_texto} · emitida em ${dataBr(x.emitida_em)} · válida até ${dataBr(x.valida_ate)}${prazo}`,
      x.sobre ? ` · de: ${x.sobre}` : ""),
    el("p", { classe: "apagado pequeno" }, x.por ? `Registrada por ${x.por}` : "", x.alertada_em ? ` · alerta de vencimento em ${data(x.alertada_em)}` : ""),
    x.ativa ? trocar : null,
    el("p", {},
      x.ativa ? botaoAcao("Não acompanhar mais", () => api("POST", `${url}/desativar`), desenhar) : null, " ",
      botaoAcao("Remover", () => (confirm("Remover esta certidão do caso? Ela e os alertas dela são apagados (use para cadastro por engano).")
        ? api("DELETE", url) : false), desenhar)));
}

function blocoCertidoes(c) {
  const caixa = el("div", {}, el("p", { classe: "apagado pequeno" }, "Carregando as certidões…"));
  const base = `/api/casos/${encodeURIComponent(c.id)}/certidoes`;
  const desenhar = async () => {
    let d;
    try { d = await api("GET", base); } catch (e) { return caixa.replaceChildren(erro(e)); }
    caixa.replaceChildren(...[
      el("p", { classe: "apagado pequeno" }, `Só a equipe vê esta parte. ${d.alerta_dias} dias antes da validade, o caso ganha um ` +
        "alerta e a equipe recebe um e-mail. A validade é a que vem impressa na certidão: o sistema não calcula."),
      avisosNaoVistos(d.alertas, c.id, desenhar),
      formCertidao(d, base, desenhar, null),
      d.certidoes.length ? d.certidoes.map((x) => cartaoCertidao(x, d, base, desenhar))
        : el("p", { classe: "apagado" }, "Nenhuma certidão cadastrada."),
    ].flat());
  };
  desenhar();
  return caixa;
}

function blocoLeis(c) {
  const caixa = el("div", {}, el("p", { classe: "apagado pequeno" }, "Carregando as leis citadas…"));
  const desenhar = async () => {
    let d;
    try { d = await api("GET", `/api/casos/${encodeURIComponent(c.id)}/leis`); } catch (e) { return caixa.replaceChildren(erro(e)); }
    caixa.replaceChildren(...[
      el("p", { classe: d.ligado ? "apagado pequeno" : "aviso-area pequeno" }, d.explicacao),
      el("p", { classe: "apagado pequeno" }, "Artigo que deixa de conferir (revogado, vetado, sumiu) ou que muda de redação vira " +
        "alerta aqui, na lista de casos e por e-mail para a equipe. A primeira leitura é a referência."),
      avisosNaoVistos(d.alertas, c.id, desenhar),
      d.leis.length ? el("table", { classe: "memoria" },
        el("thead", {}, el("tr", {}, el("th", {}, "Artigo"), el("th", {}, "Afirmações"), el("th", {}, "Situação"), el("th", {}, "Última leitura"))),
        el("tbody", {}, d.leis.map((x) => {
          const [classe, rotulo] = SELO_LEI[x.situacao] || ["", x.situacao];
          return el("tr", {},
            el("td", {}, `${x.artigo} · ${x.nome}`), el("td", {}, x.afirmacoes.join(", ")),
            el("td", {}, el("span", { classe: `selo ${classe}`, title: x.situacao_texto }, rotulo),
              x.motivo || x.erro ? el("span", { classe: "apagado pequeno" }, ` ${x.motivo || x.erro}`) : null),
            el("td", { classe: "pequeno" }, data(x.ultima_em)));
        })))
        : el("p", { classe: "apagado" }, "A análise deste caso não cita artigo de lei conferível (ou o caso ainda não tem análise)."),
    ].flat());
  };
  desenhar();
  return caixa;
}

async function telaCaso(id) {
  let c;
  try { c = await api("GET", `/api/casos/${encodeURIComponent(id)}`); } catch (e) { return mostrar(erro(e)); }
  mostrar(
    el("p", {}, el("a", { href: "#/casos" }, "← voltar aos casos")),
    el("h1", {}, `Caso ${c.numero}`),
    el("p", {}, AREAS[c.area] || c.area || "sem área", " · ", STATUS[c.status] || c.status, " · ", seloUrgencia(c.urgencia)),
    el("h2", {}, "Triagem"), blocoTriagem(c),
    el("h2", {}, "Falar com o cliente"), blocoContato(c),
    el("h2", {}, "Documentos"), blocoColeta(c),
    el("h2", {}, "Relato (pseudonimizado)"), el("div", { classe: "cartao" }, c.relato || "—"),
    el("h2", {}, "Mudar status"), blocoProximas(c),
    el("h2", {}, "Análise"), blocoPedirAnalise(c), blocoRevisao(c), blocoAnalise(c.analise, c),
    el("h2", {}, "Prazos e cálculos"), blocoCalculos(c),
    el("h2", {}, "Processos (DataJud)"), blocoProcessos(c),
    el("h2", {}, "Certidões"), blocoCertidoes(c),
    el("h2", {}, "Leis citadas"), blocoLeis(c),
    el("h2", {}, "Histórico"), lista(c.historico, (h) => `${h.em.replace("T", " ").replace("Z", " UTC")}: ${STATUS[h.de] || h.de} → ${STATUS[h.para] || h.para} (${h.por_tipo})${h.motivo ? ` — ${h.motivo}` : ""}`));
}

// ------------------------------------------------------------------ painel do escritório (sessão 30, só o administrador)
function numeroDoPainel(valor, rotulo, detalhe, alerta) {
  return el("div", { classe: `numero${alerta ? " alerta" : ""}` }, el("span", {}, rotulo), el("strong", {}, valor), el("span", { classe: "apagado pequeno" }, detalhe));
}

async function telaPainel() {
  let d;
  try { d = await api("GET", "/api/admin/painel"); } catch (e) { return mostrar(erro(e)); }
  const p = d.prazos, marcados = p.em_dia + p.depois, maior = Math.max(1, ...d.areas.map((x) => x.casos));
  const dias = (n) => `${n.toLocaleString("pt-BR")} ${n === 1 ? "dia" : "dias"}`;
  mostrar(el("h1", {}, "Painel do escritório"),
    el("p", { classe: "apagado" }, `Casos e prazos de hoje, ${dataBr(d.hoje)}. O que é do período conta os últimos ${d.periodo_dias} dias.` +
      (d.exemplos_fora ? ` Os ${d.exemplos_fora} casos de exemplo ficam de fora.` : "")),
    el("div", { classe: "numeros" },
      numeroDoPainel(p.vencidos, "Prazos vencidos em aberto", p.vencidos ? "ninguém marcou como cumprido" : "nenhum", p.vencidos > 0),
      numeroDoPainel(p.sem_responsavel, "Prazos sem responsável", `de ${plural(p.abertos, "prazo em aberto", "prazos em aberto")}`, p.sem_responsavel > 0),
      numeroDoPainel(marcados ? `${p.em_dia} de ${marcados}` : "—", "Cumpridos em dia", marcados ? "marcados até o dia do vencimento, no período" : "nenhum marcado no período"),
      numeroDoPainel(d.parados.total, "Casos parados", `sem movimento há mais de ${d.parado_dias} dias`, d.parados.total > 0),
      numeroDoPainel(d.casos.abertos, "Casos em aberto", `${plural(d.casos.novos, "novo", "novos")} no período`),
      numeroDoPainel(d.resposta.casos ? dias(d.resposta.mediana_dias) : "—", "Até a primeira resposta",
        d.resposta.casos ? `metade levou menos que isso; ${plural(d.resposta.casos, "caso respondido", "casos respondidos")} no período` : "nenhuma resposta enviada no período")),
    p.ha_mais ? el("p", { classe: "aviso-area" }, "Há mais de mil prazos em aberto: a conta dos prazos usa só os mil primeiros a vencer.") : null,
    d.pessoas.length ? el("section", {}, el("h2", {}, "Quem está com os prazos"),
      el("table", { classe: "painel" }, el("thead", {}, el("tr", {}, ["Quem responde", "Vencidos", "Próximos 7 dias", "Em aberto"].map((x) => el("th", {}, x)))),
        el("tbody", {}, d.pessoas.map((x) => el("tr", {}, el("td", {}, x.nome || el("span", { classe: "selo atencao" }, "sem responsável")),
          el("td", { classe: x.vencidos ? "forte" : "" }, x.vencidos), el("td", {}, x.em_7_dias), el("td", {}, x.abertos)))))) : null,
    d.parados.total ? el("section", {}, el("h2", {}, "Casos parados há mais tempo"),
      el("table", { classe: "painel parados" }, el("thead", {}, el("tr", {}, ["Caso", "Área", "Etapa", "Sem movimento há"].map((x) => el("th", {}, x)))),
        el("tbody", {}, d.parados.lista.map((x) => el("tr", {}, el("td", {}, el("a", { href: `#/caso/${x.id}` }, x.numero)), el("td", {}, AREAS[x.area] || x.area || "sem área"),
          el("td", {}, STATUS[x.status] || x.status), el("td", {}, dias(x.dias)))))),
      d.parados.total > d.parados.lista.length ? el("p", { classe: "apagado pequeno" }, `Mostrando ${d.parados.lista.length} de ${d.parados.total}.`) : null,
      el("p", { classe: "apagado pequeno" }, "Movimento é mudança de etapa, documento, prazo, publicação tratada ou mensagem ao cliente. Abrir o caso não conta.")) : null,
    d.areas.length ? el("section", {}, el("h2", {}, "Casos em aberto por área"),
      el("ul", { classe: "barras" }, d.areas.map((x) => el("li", {}, el("span", {}, AREAS[x.area] || x.area || "sem área"),
        el("i", { style: `width:${(100 * x.casos / maior).toFixed(1)}%`, "aria-hidden": "true" }), el("b", {}, x.casos))))) : null,
    !d.casos.abertos ? el("p", { classe: "apagado" }, "Nenhum caso em aberto. O painel se enche conforme o escritório usa o sistema.") : null);
}

// ------------------------------------------------------------------ agenda e intimações (sessão 27)
const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
const horaDaqui = (iso) => new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
const diaDaSemana = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString("pt-BR", { weekday: "long" });

// a primeira coisa que a equipe vê ao entrar: o que vence e o que chegou, com o caminho para cada um
function blocoHoje() {
  const caixa = el("p", { classe: "hoje", id: "guia-hoje", hidden: true });
  Promise.all([api("GET", "/api/agenda"), api("GET", "/api/intimacoes/novas")]).then(([a, i]) => {
    const { vencido, urgente } = a.contagem;
    const partes = [
      vencido ? el("a", { href: "#/agenda", classe: "forte" }, plural(vencido, "prazo vencido", "prazos vencidos")) : null,
      urgente ? el("a", { href: "#/agenda" }, plural(urgente, "prazo urgente", "prazos urgentes")) : null,
      i.novas ? el("a", { href: "#/intimacoes" }, plural(i.novas, "publicação para ler", "publicações para ler")) : null,
    ].filter(Boolean);
    caixa.replaceChildren(...(partes.length ? partes : [document.createTextNode("Nenhum prazo urgente e nenhuma publicação nova.")]));
    caixa.hidden = false;
  }).catch(() => { /* a lista de casos não depende disto */ });
  return caixa;
}

async function contarIntimacoes() {
  const m = document.getElementById("menu-intimacoes");
  if (m.hidden) return;
  try {
    const { novas } = await api("GET", "/api/intimacoes/novas");
    m.textContent = novas ? `Intimações (${novas})` : "Intimações";
  } catch { /* o número é um extra: sem ele, o menu continua */ }
}

// sessão 29: quem responde pelo prazo e a data que o escritório se impõe, antes da fatal. O formulário abre na linha de baixo.
function formResponsavel(p, redesenhar, fechar) {
  const caixa = el("div", {}, el("p", { classe: "apagado pequeno" }, "Carregando a equipe…"));
  const url = `/api/prazos/${encodeURIComponent(p.id)}/responsavel`;
  api("GET", url).then((d) => {
    const quem = escolha("responsavel_id", d.pessoas.map((x) => ({ codigo: x.id, nome: `${x.nome}${x.id === EU.id ? " (você)" : x.papel === "assistente" ? " (assistente)" : ""}` })), d.responsavel_id,
      d.advogado_do_caso ? `Advogado do caso: ${d.advogado_do_caso}` : "Ninguém ainda");
    const interna = el("input", { type: "date", name: "interno_em", max: d.vencimento, value: d.interno_em });
    const f = el("form", { classe: "linha responsavel" }, campo("Responsável", quem),
      p.situacao === "vencido" ? null : campo("Data interna (opcional)", interna, `até ${dataBr(d.vencimento)}, o dia em que o prazo vence`),
      el("div", { classe: "botoes" }, el("button", { type: "submit" }, "Guardar"),
        el("button", { type: "button", classe: "fantasma", ao_clicar: fechar }, "Cancelar")));
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      f.querySelector(".erro")?.remove();
      const b = f.querySelector("button[type=submit]");
      b.disabled = true;
      try {
        await api("PUT", url, { responsavel_id: quem.value || null, interno_em: interna.value || null });
        await redesenhar();
      } catch (e) { b.disabled = false; f.append(erro(e)); }
    });
    caixa.replaceChildren(f);
    quem.focus();
  }).catch((e) => caixa.replaceChildren(erro(e)));
  return caixa;
}

function linhaPrazo(p, redesenhar) {
  const forma = el("tr", { classe: "forma", hidden: true }, el("td", { colspan: "6" }));
  const abrir = el("button", { type: "button", classe: "fantasma pequeno", "aria-expanded": "false" }, p.responsavel ? "Mudar" : "Definir",
    el("span", { classe: "so-leitor" }, ` o responsável e a data interna do prazo do caso ${p.caso.numero}`));
  const fechar = () => { forma.hidden = true; abrir.setAttribute("aria-expanded", "false"); abrir.focus(); };
  abrir.addEventListener("click", () => {
    if (!forma.hidden) return fechar();
    forma.hidden = false;
    abrir.setAttribute("aria-expanded", "true");
    forma.firstChild.replaceChildren(formResponsavel(p, redesenhar, fechar));
  });
  return [el("tr", {},
    el("td", {}, el("strong", {}, dataBr(p.vencimento)), el("span", { classe: "apagado pequeno" }, ` ${p.vencimento_dia_semana || diaDaSemana(p.vencimento)}`),
      p.interno_em ? el("div", { classe: `pequeno ${p.interno_atrasado ? "interna-passou" : "apagado"}` },
        `data interna: ${dataBr(p.interno_em)}${p.interno_atrasado ? " (já passou)" : ""}`) : null),
    el("td", {}, p.descricao || plural(p.dias, "dia", "dias")),
    el("td", {}, el("a", { href: `#/caso/${p.caso.id}` }, p.caso.numero),
      el("span", { classe: "apagado pequeno" }, ` ${AREAS[p.area] || p.area || "sem área"}`)),
    el("td", { classe: "quem" }, p.responsavel ? (p.responsavel.id === EU.id ? "Você" : p.responsavel.nome)
      : el("span", { classe: "selo atencao" }, "sem responsável"), " ", abrir),
    el("td", {}, el("span", { classe: `selo ${p.situacao}` }, SITUACAO_PRAZO[p.situacao] || p.situacao),
      p.situacao === "vencido" ? null : el("span", { classe: "apagado pequeno" }, ` ${plural(p.dias_uteis_restantes, "dia útil", "dias úteis")}`)),
    el("td", {}, botaoAcao("Marcar cumprido", () => api("POST", `/api/prazos/${p.id}/cumprido`, { cumprido: true }), redesenhar))), forma];
}

function grupoPrazos(titulo, itens, redesenhar) {
  if (!itens.length) return null;
  return el("section", {}, el("h2", {}, `${titulo} (${itens.length})`),
    el("table", { classe: "agenda" }, el("thead", {}, el("tr", {}, ["Vence em", "Prazo", "Caso", "Quem responde", "Situação", ""].map((x) => el("th", {}, x)))),
      el("tbody", {}, itens.flatMap((p) => linhaPrazo(p, redesenhar)))));
}

// o resumo da manhã: só com o e-mail do escritório configurado, senão não teria como sair
function blocoResumo() {
  const caixa = el("div", { classe: "cartao", hidden: true });
  const desenhar = async () => {
    let r;
    try { r = await api("GET", "/api/agenda/resumo"); } catch (e) { caixa.hidden = false; return caixa.replaceChildren(erro(e)); }
    const quais = EU.papel === "admin" ? "todos os prazos que pedem atenção" : "os seus prazos que pedem atenção, os que estão sem responsável";
    caixa.replaceChildren(...[el("h2", {}, r.ligado ? "Resumo da manhã por e-mail: ligado" : "Resumo da manhã por e-mail"),
      el("p", {}, `De segunda a sexta, a partir das 7h: ${quais} e quantas publicações esperam leitura. Dia sem nada não tem e-mail.`),
      el("p", { classe: "apagado pequeno" }, "Ele leva só o número interno do caso, a área, as datas e quem responde: nem cliente, nem processo. " +
        "Sai deste computador, com o site aberto."),
      r.tem_email ? null : el("p", { classe: "aviso-area pequeno" }, r.ligado
        ? "O e-mail do escritório não está configurado neste computador: enquanto isso, o resumo não sai."
        : "Para ligar, primeiro configure o e-mail do escritório neste computador. O README explica, em “E-mail do escritório”."),
      r.ligado || r.tem_email ? botaoAcao(r.ligado ? "Desligar" : "Receber o resumo", () => api("POST", "/api/agenda/resumo", { ligar: !r.ligado }), desenhar) : null,
    ].filter(Boolean));
    caixa.hidden = false;
  };
  desenhar();
  return caixa;
}

let FILTRO_AGENDA = "todos";
const FILTROS_AGENDA = { todos: ["Todos", () => true], meus: ["Os meus", (p) => p.responsavel?.id === EU.id],
                         sem: ["Sem responsável", (p) => !p.responsavel] };

async function telaAgenda() {
  let d;
  try { d = await api("GET", "/api/agenda"); } catch (e) { return mostrar(erro(e)); }
  const passa = FILTROS_AGENDA[FILTRO_AGENDA][1];
  const de = (s) => d.prazos.filter((p) => p.situacao === s && passa(p));
  const { vencido, urgente, no_prazo } = d.contagem;
  const filtros = d.prazos.length ? el("div", { classe: "filtros", role: "group", "aria-label": "Quais prazos mostrar" },
    Object.entries(FILTROS_AGENDA).map(([k, [nome, serve]]) => el("button", { type: "button", classe: "fantasma", "aria-pressed": String(k === FILTRO_AGENDA),
      ao_clicar: () => { FILTRO_AGENDA = k; telaAgenda(); } }, `${nome} (${d.prazos.filter(serve).length})`))) : null;
  const baixar = el("button", { type: "button", classe: "fantasma", ao_clicar: async (ev) => {
    const b = ev.currentTarget;
    b.disabled = true;
    try {
      const url = URL.createObjectURL(await baixarBlob("/api/agenda.ics"));
      const a = el("a", { href: url, download: "prazos.ics" });
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) { b.after(erro(e)); }
    b.disabled = false;
  } }, "Baixar para o Google Agenda ou o Outlook");
  const grupo = (titulo, itens) => grupoPrazos(titulo, itens, () => telaAgenda());
  mostrar(el("h1", {}, "Agenda"),
    el("p", {}, d.prazos.length
      ? `${plural(vencido, "vencido", "vencidos")}, ${plural(urgente, "urgente", "urgentes")} e ${no_prazo} no prazo, nos casos que você vê.`
      : "Nenhum prazo em aberto nos casos que você vê. Os prazos calculados nos casos e nas intimações aparecem aqui."),
    filtros,
    d.prazos.length && !d.prazos.some(passa) ? el("p", { classe: "apagado" }, "Nenhum prazo neste filtro.") : null,
    d.ha_mais ? el("p", { classe: "aviso-area" }, "A lista mostra os mil primeiros prazos. Marque os cumpridos para ver os seguintes.") : null,
    grupo("Vencidos", de("vencido")),
    grupo("Urgentes: menos de 5 dias úteis", de("urgente")),
    grupo("Depois", de("no_prazo")),
    d.certidoes.length ? el("section", {}, el("h2", {}, `Certidões que vencem em até 30 dias (${d.certidoes.length})`),
      lista(d.certidoes, (x) => [el("a", { href: `#/caso/${x.caso.id}` }, x.caso.numero), ` ${x.nome}: `,
        x.dias < 0 ? `venceu em ${dataBr(x.valida_ate)}` : `vale até ${dataBr(x.valida_ate)}`])) : null,
    d.prazos.length ? el("p", {}, baixar) : null,
    d.prazos.length ? el("p", { classe: "apagado pequeno" }, "O arquivo leva só o número interno do caso e a área: nem cliente, nem processo. " +
      "Ele é uma foto de agora; depois de um prazo novo, baixe de novo.") : null,
    blocoResumo());
}

// ---- intimações do DJEN
function cartaoMinhaOab(d, redesenhar) {
  const o = d.minha_oab;
  const explica = el("p", { classe: "apagado pequeno" }, d.djen.explicacao);
  if (!d.pode_ligar) return el("div", { classe: "cartao" }, el("p", {}, "Esta conta não tem OAB. As publicações aparecem quando forem ligadas a um caso que você vê."), explica);
  const alternar = (ligar) => async () => { await api("POST", "/api/intimacoes/acompanhar", { ligar }); };
  if (!o.ligada) {
    return el("div", { classe: "cartao", id: "guia-oab" }, el("h2", {}, "Receber as publicações da sua OAB"),
      el("p", {}, "O sistema lê o Diário de Justiça Eletrônico Nacional por você. Cada publicação chega com o texto, e o prazo sai dela em poucos cliques."),
      explica, d.djen.ligado ? el("p", {}, botaoAcao("Acompanhar a minha OAB", alternar(true), redesenhar)) : null);
  }
  const alerta = o.erro || o.incompleta || o.atrasada;
  return el("div", { classe: "cartao" },
    el("p", {}, el("strong", {}, `OAB ${o.oab}`), o.na_fila ? " · lendo o Diário agora" : ` · última leitura: ${o.ultima_em ? horaDaqui(o.ultima_em) : "ainda não terminou"}`,
      o.proxima_em && !o.na_fila ? ` · próxima: ${horaDaqui(o.proxima_em)}` : ""),
    alerta ? el("p", { classe: "erro", role: "alert" }, "Confira o Diário no site oficial: ",
      o.erro ? `a última leitura falhou (${o.erro}).` : o.incompleta ? "a última leitura não trouxe tudo." : "faz mais de um dia que a leitura não termina.") : null,
    explica,
    el("p", { classe: "botoes" }, botaoAcao("Ler o Diário agora", () => api("POST", "/api/intimacoes/consultar"), redesenhar),
      botaoAcao("Parar de acompanhar", async () => (confirm("Parar de ler o Diário para a sua OAB? As publicações que já chegaram continuam aqui.")
        ? alternar(false)() : false), redesenhar)));
}

function formPrazoIntimacao(v, redesenhar) {
  const s = v.sugestoes.find((x) => x.dias);
  const rito = escolha("rito", [{ codigo: "cpc", nome: "Processo civil (CPC)" }, { codigo: "juizado", nome: "Juizado Especial Cível" },
    { codigo: "clt", nome: "Processo do trabalho (CLT)" }, { codigo: "cpp", nome: "Processo penal (CPP)" }], v.rito_sugerido);
  const excecao = campo("Exceção da lei (só processo penal)", escolha("excecao_cpp", [{ codigo: "reu_preso", nome: "réu preso" },
    { codigo: "maria_da_penha", nome: "Lei Maria da Penha" }, { codigo: "urgente", nome: "medida urgente" }], "", "nenhuma: o prazo fica suspenso no recesso"));
  const ajustar = () => { excecao.hidden = rito.value !== "cpp"; };
  rito.addEventListener("change", ajustar); ajustar();
  const f = el("form", { classe: "linha" },
    campo("Rito", rito, "sugerido pela classe do processo: confira"),
    campo("Prazo em dias", el("input", { type: "number", name: "dias", min: "1", max: "365", required: true, value: s ? s.dias : null }),
      s ? `sugerido pelo texto: “${s.trecho}”` : "o texto não diz um prazo em dias"),
    el("label", { classe: "marcar" }, el("input", { type: "checkbox", name: "em_dobro" }), " Prazo em dobro (Fazenda, MP, Defensoria…)"),
    excecao,
    campo("Descrição (opcional)", el("input", { type: "text", name: "descricao", maxlength: "200", placeholder: "ex.: réplica" })),
    el("button", { type: "submit" }, "Calcular e pôr na agenda"));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const b = f.querySelector("button[type=submit]"), d = new FormData(f);
    b.disabled = true;
    const corpo = { rito: d.get("rito"), dias: Number(d.get("dias")), em_dobro: d.get("em_dobro") === "on", descricao: d.get("descricao") || null };
    if (corpo.rito === "cpp" && d.get("excecao_cpp")) corpo.excecao_cpp = d.get("excecao_cpp");
    try {
      const p = await api("POST", `/api/intimacoes/${v.id}/prazo`, corpo);
      f.replaceWith(el("div", {}, el("p", { classe: "ok", role: "status" }, "Prazo na agenda. Confira a memória de cálculo."), cartaoPrazo(p, true),
        el("p", {}, el("a", { href: "#/agenda" }, "Ver a agenda")), botaoAcao("Continuar nas intimações", async () => {}, redesenhar)));
      contarIntimacoes();
    } catch (e) { b.disabled = false; f.append(erro(e)); }
  });
  return f;
}

function detalheIntimacao(v, redesenhar, recarregar) {
  const decidiveis = v.situacao === "nova";
  const casos = v.casos || [];
  const escolherCaso = el("form", { classe: "linha" }, campo("Caso desta publicação", escolha("caso", casos.map((c) => (
    { codigo: c.id, nome: `${c.numero} · ${AREAS[c.area] || c.area || "sem área"}` })), "", "escolha o caso"),
    "cadastrando o processo no caso, as próximas publicações dele já chegam ligadas"), el("button", { type: "submit" }, "Ligar ao caso"));
  escolherCaso.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const caso_id = new FormData(escolherCaso).get("caso");
    if (!caso_id) return;
    try { await api("POST", `/api/intimacoes/${v.id}/caso`, { caso_id }); await recarregar(); } catch (e) { escolherCaso.append(erro(e)); }
  });
  const fora = v.sugestoes.filter((x) => !x.dias);
  return el("div", {},
    v.cancelada ? el("p", { classe: "erro" }, "O tribunal cancelou esta publicação. Se ela já virou prazo, confira no processo antes de desistir dele.") : null,
    el("div", { classe: "mensagem texto-diario" }, v.texto || "A publicação veio sem texto: abra no site do tribunal."),
    v.cortado ? el("p", { classe: "aviso-area pequeno" }, "O texto é longo e foi cortado aqui: leia o final no site do tribunal.") : null,
    v.link ? el("p", {}, el("a", { href: v.link, target: "_blank", rel: "noopener noreferrer" }, "Abrir no site do tribunal")) : null,
    fora.length ? el("p", { classe: "aviso-area pequeno" }, `O texto fala em ${fora.map((x) => x.texto).join(" e ")}: a calculadora conta só dias. Faça essa conta à mão.`) : null,
    !decidiveis ? el("p", { classe: "apagado" }, v.situacao === "com_prazo" ? "Já virou prazo na agenda." : "Marcada como sem prazo.",
      v.situacao === "sem_prazo" ? [" ", botaoAcao("Voltar para as novas", () => api("POST", `/api/intimacoes/${v.id}/reabrir`), redesenhar)] : null) : null,
    decidiveis ? el("div", { classe: "duas-colunas" },
      el("div", { classe: "cartao calc" }, el("h3", {}, "Tem prazo"), v.caso ? formPrazoIntimacao(v, redesenhar)
        : v.ligada ? el("p", {}, "Esta publicação está ligada a um caso que você não vê.")
          : casos.length ? escolherCaso : el("p", {}, "Você ainda não vê nenhum caso em aberto: o prazo precisa de um caso.")),
      el("div", { classe: "cartao calc" }, el("h3", {}, "Não tem prazo"),
        EU.papel === "assistente" ? el("p", {}, "Só o advogado pode dizer que uma publicação não tem prazo.")
          : [el("p", {}, "Sai das novas e continua em “Tratadas”, com o seu nome e a hora."),
            botaoAcao("Marcar como sem prazo", () => api("POST", `/api/intimacoes/${v.id}/sem-prazo`), redesenhar)])) : null);
}

function cartaoIntimacao(x, redesenhar) {
  const dentro = el("div", { hidden: true });
  const abrir = el("button", { type: "button", classe: "fantasma", "aria-expanded": "false" }, "Ler e decidir");
  const carregar = async () => {
    try { dentro.replaceChildren(detalheIntimacao(await api("GET", `/api/intimacoes/${x.id}`), redesenhar, carregar)); }
    catch (e) { dentro.replaceChildren(erro(e)); }
  };
  abrir.addEventListener("click", async () => {
    const vai = dentro.hidden;
    abrir.setAttribute("aria-expanded", String(vai));
    abrir.textContent = vai ? "Fechar" : "Ler e decidir";
    dentro.hidden = !vai;
    if (vai) await carregar();
  });
  return el("article", { classe: "cartao" },
    el("p", {}, el("strong", {}, `${x.tribunal}, ${dataBr(x.disponibilizada_em)}`), ` ${diaDaSemana(x.disponibilizada_em)} · processo ${x.numero} `,
      x.cancelada ? el("span", { classe: "selo urgente" }, "cancelada") : null),
    el("p", { classe: "apagado pequeno" }, [x.tipo, x.classe, x.orgao].filter(Boolean).join(" · "),
      x.caso ? [" · caso ", el("a", { href: `#/caso/${x.caso.id}` }, x.caso.numero)] : x.ligada ? "" : " · ainda sem caso"),
    abrir, dentro);
}

async function telaIntimacoes(filtro) {
  const f = ["novas", "tratadas", "todas"].includes(filtro) ? filtro : "novas";
  let d;
  try { d = await api("GET", `/api/intimacoes?filtro=${f}`); } catch (e) { return mostrar(erro(e)); }
  const redesenhar = () => { contarIntimacoes(); return telaIntimacoes(f); };
  const vazio = { novas: "Nenhuma publicação esperando você.", tratadas: "Nenhuma publicação tratada ainda.", todas: "Nenhuma publicação ainda." }[f];
  mostrar(el("h1", {}, "Intimações"), cartaoMinhaOab(d, redesenhar),
    el("div", { classe: "botoes", role: "group", "aria-label": "Mostrar" }, [["novas", "Novas"], ["tratadas", "Tratadas"], ["todas", "Todas"]].map(([k, n]) =>
      el("button", { type: "button", classe: k === f ? "" : "fantasma", "aria-pressed": String(k === f), ao_clicar: () => telaIntimacoes(k) }, n))),
    d.ha_mais ? el("p", { classe: "aviso-area" }, "Há mais publicações do que cabe aqui: trate as primeiras para ver as seguintes.") : null,
    d.intimacoes.length ? d.intimacoes.map((x) => cartaoIntimacao(x, redesenhar)) : el("p", { classe: "apagado" }, vazio));
  if (d.minha_oab.na_fila) setTimeout(() => { if (location.hash === "#/intimacoes" && !document.querySelector("article [aria-expanded=true]")) redesenhar(); }, 4000);
}

// ------------------------------------------------------------------ usuários (admin)
async function telaUsuarios(msg, eErro) {
  let d;
  try { d = await api("GET", "/api/usuarios"); } catch (e) { return mostrar(erro(e)); }
  const zerar = (u) => el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
    if (!confirm(`Zerar a verificação em duas etapas de ${u.nome}? Faça isto só depois de conferir a identidade da ` +
                 "pessoa (ela perdeu o celular e os códigos de recuperação).")) return;
    try { const r = await api("POST", `/api/usuarios/${encodeURIComponent(u.id)}/zerar-segundo-fator`); telaUsuarios(r.aviso); }
    catch (e) { telaUsuarios(e.message, true); }
  } }, "Zerar 2º fator");
  mostrar(el("h1", {}, "Usuários"), aviso(msg, eErro ? undefined : "ok"), el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, "Nome"), el("th", {}, "Papel"), el("th", {}, "OAB"), el("th", {}, "Áreas"),
      el("th", {}, "Ativo"), el("th", {}, "2º fator"), el("th", {}, ""))),
    el("tbody", {}, d.usuarios.map((u) => el("tr", {}, el("td", {}, u.nome), el("td", {}, u.papel), el("td", {}, u.oab || "—"),
      el("td", {}, u.areas.map((a) => AREAS[a] || a).join(", ") || "—"), el("td", {}, u.ativo ? "sim" : "não"),
      el("td", {}, u.segundo_fator ? "✓ ativo" : "não cadastrado"),
      el("td", {}, u.segundo_fator && u.id !== EU.id ? zerar(u) : null))))));
}

// ------------------------------------------------------------------ minha conta
function blocoNovosCodigos() {
  const senha = el("input", { type: "password", required: true, autocomplete: "current-password" });
  const codigo = el("input", { required: true, autocomplete: "one-time-code", inputmode: "numeric", maxlength: "6" });
  const caixa = el("div", {});
  const f = el("form", { classe: "linha" },
    el("p", { classe: "apagado pequeno" }, "Gastou ou perdeu os códigos de recuperação? Gere outros (os antigos deixam ",
      "de valer). Por segurança, pedimos a senha e um código do aplicativo."),
    el("label", {}, "Senha", senha), el("label", {}, "Código do aplicativo", codigo),
    el("button", { type: "submit" }, "Gerar códigos novos"));
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const r = await api("POST", "/api/auth/segundo-fator/novos-codigos", { senha: senha.value, codigo: codigo.value });
      caixa.replaceChildren(blocoCodigosRecuperacao(r.codigos_recuperacao, () => { location.hash = "#/"; }));
      f.remove();
    } catch (e) { caixa.replaceChildren(aviso(e.message)); }
  });
  return el("div", { classe: "cartao" }, el("h2", {}, "Verificação em duas etapas: ✓ ativa"), f, caixa);
}

async function telaConta() {
  const partes = [el("h1", {}, "Minha conta"), el("p", {}, `${EU.nome} · ${EU.papel}`), blocoNovosCodigos()];
  if (EU.papel === "cliente") partes.push(await blocoPrivacidade());
  mostrar(...partes);
}

function cartoesServicos(servicos) {
  // sessão 07 (pedido do usuário): o cliente escolhe o serviço e o caso já abre na área dele
  return el("div", { classe: "servicos" }, servicos.map((s) =>
    el("a", { href: `#/novo/${s.codigo}`, classe: "servico" }, el("strong", {}, s.titulo), el("span", { classe: "pequeno apagado" }, s.descricao))));
}

async function telaCliente() {
  let d, f;
  try { [d, f] = await Promise.all([api("GET", "/api/cliente/casos"), api("GET", "/api/triagem/formulario")]); }
  catch (e) { return mostrar(erro(e)); }
  const linhas = d.casos.map((c) => {
    const tr = el("tr", { classe: "clicavel", tabindex: "0" }, el("td", {}, c.numero), el("td", {}, c.area_nome || "a definir"),
      el("td", {}, c.situacao), el("td", {}, c.documentos_pendentes ? `${c.documentos_pendentes} obrigatório(s) faltando` : "—"),
      el("td", { classe: "apagado pequeno" }, data(c.criado_em)));
    const abrir = () => { location.hash = `#/meu-caso/${c.id}`; };
    tr.addEventListener("click", abrir);
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter") abrir(); });
    return tr;
  });
  mostrar(el("h1", {}, `Olá, ${EU.nome}`),
    el("h2", {}, "Do que você precisa?"),
    el("p", { classe: "apagado pequeno" }, "Escolha o assunto: o caso já chega na equipe certa, com a lista de documentos dela."),
    cartoesServicos(f.servicos || []),
    el("p", {}, "Não achou o seu assunto? ", el("a", { href: "#/novo" }, "Conte o caso com as suas palavras →")),
    el("h2", { id: "guia-meus-casos" }, "Meus casos"),
    d.casos.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Número"), el("th", {}, "Área"), el("th", {}, "Situação"),
      el("th", {}, "Documentos"), el("th", {}, "Enviado em"))), el("tbody", {}, linhas))
      : el("p", { classe: "apagado" }, "Você ainda não contou nenhum caso."),
    el("p", { classe: "pequeno" }, el("a", { href: "#/conta" }, "Minha conta e privacidade (LGPD) →")));
}

function linhaEnvolvido(lista) {
  const nome = el("input", { maxlength: "120", placeholder: "Nome da pessoa ou da empresa", "aria-label": "Nome" });
  const tipo = el("select", { "aria-label": "Tipo" }, el("option", { value: "pessoa" }, "pessoa"), el("option", { value: "empresa" }, "empresa"));
  const linha = el("div", { classe: "linha-envolvido" }, nome, tipo,
    el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: () => linha.remove() }, "tirar"));
  lista.append(linha);
  nome.focus();
}

async function telaNovoCaso(msg, codigoServico) {
  let f;
  try { f = await api("GET", "/api/triagem/formulario"); } catch (e) { return mostrar(erro(e)); }
  const servico = codigoServico ? (f.servicos || []).find((s) => s.codigo === codigoServico) : null;
  if (codigoServico && !servico) { history.replaceState(null, "", "#/"); return telaCliente(); }
  const relato = el("textarea", { rows: "9", required: true, maxlength: String(f.limites.relato_max),
    placeholder: "O que aconteceu? Quando (datas)? Quem está envolvido? Há prisão, audiência marcada, prazo ou bloqueio de conta?" });
  const envolvidos = el("div", { classe: "envolvidos" });
  const area = el("select", { "aria-label": "Área que você acha (opcional)" }, el("option", { value: "" }, "não sei"),
    f.areas.map((a) => el("option", { value: a.codigo }, a.nome)));
  const perguntas = el("ul", { classe: "apagado pequeno" });
  area.addEventListener("change", () => {
    const a = f.areas.find((x) => x.codigo === area.value);
    perguntas.replaceChildren(...(a ? a.perguntas.map((q) => el("li", {}, q)) : []));
  });
  const form = el("form", { classe: "linha largo" },
    el("label", {}, "Conte o seu caso", relato),
    el("p", { classe: "apagado pequeno" }, `De ${f.limites.relato_min} a ${f.limites.relato_max} letras. Os documentos você manda depois, `,
      "pela lista que aparece quando o caso entra."),
    el("fieldset", { classe: "coluna" }, el("legend", {}, "Pessoas e empresas envolvidas (opcional)"),
      el("p", { classe: "apagado pequeno" }, "Liste os nomes que aparecem no relato: antes de qualquer análise automática eles são ",
        "trocados por marcadores ([PESSOA_1], [EMPRESA_1]). O seu nome, CPF, RG, telefone, e-mail, endereço com número e placa ",
        "saem sozinhos. Evite escrever dados de saúde ou nomes que não estejam na lista: o escritório confere o texto antes."),
      envolvidos,
      el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: () => linhaEnvolvido(envolvidos) }, "+ adicionar")),
    servico ? el("div", { classe: "cartao pequeno" }, el("strong", {}, "Ajuda para contar: "), lista(servico.perguntas, (q) => q))
      : el("label", {}, "Área que você acha (opcional — quem decide é o escritório)", area),
    servico ? null : perguntas,
    el("button", { type: "submit" }, "Enviar ao escritório"));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const botao = form.querySelector("button[type=submit]");
    if (botao.disabled) return;
    botao.disabled = true;
    const lista = [...envolvidos.querySelectorAll(".linha-envolvido")]
      .map((l) => ({ nome: l.querySelector("input").value.trim(), tipo: l.querySelector("select").value }))
      .filter((x) => x.nome);
    try {
      const r = await api("POST", "/api/cliente/casos", { relato: relato.value, envolvidos: lista,
        area_sugerida: servico ? null : (area.value || null), servico: servico ? servico.codigo : null });
      telaCasoEnviado(r);
    } catch (e) { botao.disabled = false; telaNovoCasoErro(form, e); }
  });
  mostrar(el("p", {}, el("a", { href: "#/" }, "← meus casos")),
    el("h1", {}, servico ? servico.titulo : "Contar um caso novo"),
    servico ? el("p", { classe: "apagado" }, servico.descricao, ` (área: ${servico.area_nome})`) : null,
    aviso(msg), form);
}

function telaNovoCasoErro(form, e) {
  form.querySelector("p.erro")?.remove();
  form.prepend(erro(e));
}

function telaCasoEnviado(r) {
  mostrar(el("h1", {}, `Caso ${r.numero} recebido`),
    el("div", { classe: "cartao" },
      r.urgencia === "urgente" ? el("p", { classe: "erro", role: "alert" }, "Marcamos o seu caso como URGENTE: ele vai para o topo da fila do escritório.") : null,
      el("p", {}, r.area ? `Área: ${AREAS_CLIENTE[r.area] || r.area}. ` : "A área ainda vai ser definida pela equipe do escritório. ",
        r.status === "aguardando_documentos" ? "A lista de documentos já está no caso: você já pode fotografar ou enviar." : ""),
      el("p", {}, el("a", { href: `#/meu-caso/${r.id}` }, "Abrir o caso →"))));
}

let AREAS_CLIENTE = {};
const LIMITE_ARQUIVO = 10 * 1024 * 1024;
let pararCamera = () => {};

function painelEnvio(caso, item) {
  // tirar a foto (câmera do computador ou do celular) ou escolher o arquivo; o servidor lê e identifica
  pararCamera();
  const msg = el("p", { role: "status", classe: "pequeno" });
  const video = el("video", { classe: "camera", autoplay: true, playsinline: true, muted: true, hidden: true });
  const previa = el("img", { classe: "previa", alt: "Prévia da foto", hidden: true });
  let fluxo = null, foto = null;
  const parar = () => { if (fluxo) fluxo.getTracks().forEach((t) => t.stop()); fluxo = null; video.hidden = true; bTirar.hidden = true; };
  pararCamera = parar;
  window.addEventListener("hashchange", parar, { once: true });
  const mandar = async (blob, nome) => {
    if (blob.size > LIMITE_ARQUIVO) { msg.textContent = "Arquivo grande demais (até 10 MB). Tire a foto de novo ou envie um PDF menor."; return; }
    bEnviar.disabled = true; bArquivo.disabled = true;
    msg.textContent = "Enviando e lendo o documento…";
    try {
      const q = new URLSearchParams({ nome: (nome || "documento").slice(0, 200) });
      if (item) q.set("item", item.codigo);
      const r = await enviarBytes(`/api/cliente/casos/${encodeURIComponent(caso.id)}/documentos?${q}`, blob);
      parar();
      await telaMeuCaso(caso.id, r.mensagem);
    } catch (e) { bEnviar.disabled = false; bArquivo.disabled = false; msg.textContent = e.message; }
  };
  const bArquivo = el("input", { type: "file", accept: "image/jpeg,image/png,application/pdf", "aria-label": "Escolher a foto ou o PDF" });
  bArquivo.addEventListener("change", () => { const f = bArquivo.files[0]; if (f) mandar(f, f.name); });
  const bCamera = el("button", { type: "button", ao_clicar: async () => {
    msg.textContent = "";
    if (!navigator.mediaDevices?.getUserMedia) { msg.textContent = "Este navegador não abre a câmera aqui: use “Escolher arquivo”."; return; }
    try {
      parar();
      fluxo = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false });
      video.srcObject = fluxo;
      video.hidden = false; bTirar.hidden = false; previa.hidden = true; bEnviar.hidden = true; bOutra.hidden = true;
    } catch { msg.textContent = "Não deu para abrir a câmera (permissão negada ou sem câmera). Use “Escolher arquivo”."; }
  } }, "📷 Usar a câmera");
  const bTirar = el("button", { type: "button", hidden: true, ao_clicar: () => {
    const cv = document.createElement("canvas");
    cv.width = video.videoWidth; cv.height = video.videoHeight;
    cv.getContext("2d").drawImage(video, 0, 0);
    previa.src = cv.toDataURL("image/jpeg", 0.85);
    previa.hidden = false;
    cv.toBlob((b) => { foto = b; bEnviar.hidden = false; bOutra.hidden = false; }, "image/jpeg", 0.9);
    parar();
  } }, "Tirar a foto");
  const bEnviar = el("button", { type: "button", hidden: true, ao_clicar: () => { if (foto) mandar(foto, "foto.jpg"); } }, "Enviar esta foto");
  const bOutra = el("button", { type: "button", classe: "fantasma", hidden: true, ao_clicar: () => bCamera.click() }, "Tirar outra");
  return el("div", { classe: "cartao envio", role: "region", "aria-label": "Enviar documento" },
    el("h3", {}, item ? `Enviar: ${item.nome}` : "Enviar um documento — o sistema identifica qual é"),
    el("p", { classe: "apagado pequeno" }, "O documento inteiro na foto, com boa luz e sem reflexo; frente e verso em fotos ",
      "separadas. Foto (JPEG ou PNG) ou PDF, até 10 MB. O arquivo é guardado cifrado neste computador do escritório."),
    el("div", { classe: "botoes" }, bCamera, el("label", { classe: "botao-arquivo" }, "Escolher arquivo ", bArquivo)),
    video, previa, el("div", { classe: "botoes" }, bTirar, bEnviar, bOutra), msg);
}

async function telaMeuCaso(id, recado) {
  let c;
  try { c = await api("GET", `/api/cliente/casos/${encodeURIComponent(id)}`); } catch (e) { return mostrar(erro(e)); }
  const st = { pendente: "falta", recebido: "recebido — o escritório vai conferir", em_ocr: "lendo", validado: "✓ conferido",
               recusado: "recusado — envie de novo", dispensado: "dispensado" };
  const area = el("div");
  const abrir = (item) => { area.replaceChildren(painelEnvio(c, item)); area.scrollIntoView({ behavior: "smooth", block: "nearest" }); };
  const podeEnviar = (d) => c.recebe_documentos && ["pendente", "recusado", "recebido"].includes(d.status);
  const enviados = c.documentos || [];
  mostrar(el("p", {}, el("a", { href: "#/" }, "← meus casos")),
    el("h1", {}, `Caso ${c.numero}`),
    el("p", {}, c.servico ? `${c.servico} · ` : "", c.area_nome || "área a definir pelo escritório", " · ", c.situacao),
    aviso(recado, "ok"),
    c.resposta ? el("div", { classe: "cartao resposta" }, el("h2", {}, "Resposta do escritório"),
      el("div", { classe: "mensagem" }, c.resposta.mensagem),
      el("p", { classe: "apagado pequeno" }, `Enviada por ${c.resposta.advogado} em ${data(c.resposta.enviada_em)}`)) : null,
    el("h2", {}, "Documentos"),
    c.recebe_documentos ? el("p", {}, el("button", { type: "button", ao_clicar: () => abrir(null) },
      "📷 Fotografar ou enviar um documento"), el("span", { classe: "apagado pequeno" }, " — o sistema lê e põe no item certo da lista")) : null,
    area,
    c.checklist.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Documento"), el("th", {}, "Para quê"), el("th", {}, ""),
      el("th", {}, "Situação"), el("th", {}, ""))),
      el("tbody", {}, c.checklist.map((d) => el("tr", {}, el("td", {}, d.nome), el("td", { classe: "apagado pequeno" }, d.por_que),
        el("td", {}, d.obrigatorio ? "obrigatório" : "ajuda"), el("td", {}, st[d.status] || d.status),
        el("td", {}, podeEnviar(d) ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: () => abrir(d) }, "Enviar") : null)))))
      : el("p", { classe: "apagado" }, "A lista de documentos aparece quando a área do caso for definida."),
    enviados.length ? el("h3", {}, "O que você enviou") : null,
    enviados.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Enviado em"), el("th", {}, "No item"),
      el("th", {}, "O sistema leu como"), el("th", {}, "Situação"), el("th", {}, ""))),
      el("tbody", {}, enviados.map((x) => el("tr", {}, el("td", { classe: "pequeno" }, data(x.enviado_em)), el("td", {}, x.item_nome || "—"),
        el("td", { classe: "pequeno" }, x.identificado || (x.lido ? "não identificado" : "não deu para ler")),
        el("td", { classe: "pequeno" }, x.situacao),
        el("td", {}, x.pode_apagar ? el("button", { type: "button", classe: "fantasma pequeno", ao_clicar: async () => {
          if (!confirm("Apagar este documento? Ele sai do caso e do computador do escritório.")) return;
          try { await api("DELETE", `/api/cliente/casos/${encodeURIComponent(c.id)}/documentos/${encodeURIComponent(x.id)}`);
            await telaMeuCaso(c.id, "Documento apagado."); }
          catch (e) { document.getElementById("tela").prepend(erro(e)); }
        } }, "Apagar") : null))))) : null,
    el("h2", {}, "O que você escreveu"), el("div", { classe: "cartao" }, c.relato || "—"),
    el("h2", {}, "Andamento"), lista(c.historico, (h) => `${data(h.em)}: ${h.nome}`),
    el("p", { classe: "apagado pequeno" }, "A análise do escritório só aparece aqui depois de aprovada por um advogado."));
}

// ------------------------------------------------------------------ LGPD: o titular (cliente) e o escritório (admin)
const FINALIDADE = { atendimento_juridico: "Atendimento jurídico", analise_por_ia: "Análise por IA (relato sem identificação)",
                     comunicacao: "Comunicações do escritório" };
const PEDIDO = { acesso: "Acesso completo aos dados", correcao: "Correção", exclusao: "Exclusão / anonimização",
                 portabilidade: "Portabilidade (cópia para outro fornecedor)", revogacao: "Revogação de consentimento",
                 bloqueio: "Bloqueio (suspender o uso de algum dado)", compartilhamento: "Com quem meus dados foram compartilhados" };
const PEDIDO_STATUS = { aberto: "em aberto", atendido: "atendido", negado_com_motivo: "negado (com motivo)" };
const data = (iso) => (iso ? iso.replace("T", " ").replace("Z", " UTC") : "—");

async function blocoPrivacidade() {
  let d;
  try { d = await api("GET", "/api/eu/dados"); } catch (e) { return erro(e); }
  const ativo = (f) => d.consentimentos.some((x) => x.finalidade === f && !x.revogado_em);
  const iaAtiva = ativo("analise_por_ia");
  const tipo = el("select", {}, Object.entries(PEDIDO).map(([k, v]) => el("option", { value: k }, v)));
  const detalhe = el("textarea", { maxlength: "2000", rows: "3" });
  const pedir = el("form", { classe: "linha" }, el("label", {}, "Tipo de pedido", tipo),
    el("label", {}, "Detalhe (na correção, diga o que mudar)", detalhe), el("button", { type: "submit" }, "Enviar pedido"));
  pedir.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("POST", "/api/eu/pedidos", { tipo: tipo.value, detalhe: detalhe.value || null }); telaConta(); }
    catch (e) { pedir.prepend(aviso(e.message)); }
  });
  const exportar = el("button", { type: "button", classe: "fantasma", ao_clicar: async () => {
    try {
      const dados = await api("GET", "/api/eu/exportar");
      const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(dados, null, 2)], { type: "application/json" })),
                          download: "meus-dados.json" });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    } catch (e) { alert(e.message); }
  } }, "Baixar todos os meus dados (JSON)");
  return el("div", {},
    el("h2", {}, "Privacidade (LGPD)"),
    el("div", { classe: "cartao" },
      el("p", {}, el("strong", {}, "O que guardamos: "), `${d.tipo} · ${d.nome} · documento ${d.documento} · ${d.email || "—"}`,
        d.telefone ? ` · ${d.telefone}` : "", ` · conta criada em ${data(d.conta_criada_em)}`),
      el("p", { classe: "apagado pequeno" }, d.como_guardamos, ". ", el("a", { href: "/termo.html", target: "_blank", rel: "noopener" }, "Termo de privacidade")),
      exportar),
    el("div", { classe: "cartao" }, el("h2", {}, "Consentimentos"),
      lista(d.consentimentos, (x) => `${FINALIDADE[x.finalidade] || x.finalidade} — aceito em ${data(x.aceito_em)} (termo ${x.versao_termo})` +
        (x.revogado_em ? ` · retirado em ${data(x.revogado_em)}` : "")),
      el("button", { type: "button", classe: "fantasma", ao_clicar: async () => {
        try { await api("POST", "/api/eu/consentimentos", { finalidade: "analise_por_ia", aceito: !iaAtiva }); telaConta(); }
        catch (e) { alert(e.message); }
      } }, iaAtiva ? "Retirar o consentimento da análise por IA" : "Dar o consentimento da análise por IA")),
    el("div", { classe: "cartao" }, el("h2", {}, "Seus pedidos (resposta completa em até 15 dias)"),
      lista(d.pedidos, (p) => `${PEDIDO[p.tipo] || p.tipo} — recebido ${data(p.recebido_em)}, responder até ${data(p.responder_ate)}: ` +
        `${PEDIDO_STATUS[p.status] || p.status}${p.motivo ? ` — ${p.motivo}` : ""}`),
      pedir));
}

async function telaPedidosLgpd(msg, eErro) {
  let d;
  try { d = await api("GET", "/api/lgpd/pedidos"); } catch (e) { return mostrar(erro(e)); }
  const acoes = (p) => {
    const motivo = el("input", { maxlength: "1000", "aria-label": "resposta ou motivo",
      placeholder: p.tipo === "compartilhamento" ? "com quem foi compartilhado (obrigatório)" : "resposta ou motivo (obrigatório para negar)" });
    const concluir = async (status) => {
      const aviso_ = p.tipo === "exclusao" && status === "atendido"
        ? "Atender a EXCLUSÃO anonimiza a conta do cliente (não tem volta). Confirma?" : `Marcar como ${PEDIDO_STATUS[status]}?`;
      if (!confirm(aviso_)) return;
      try { await api("POST", `/api/lgpd/pedidos/${encodeURIComponent(p.id)}/concluir`, { status, motivo: motivo.value || null }); telaPedidosLgpd("Pedido concluído."); }
      catch (e) { telaPedidosLgpd(e.message, true); }
    };
    return el("div", { classe: "botoes" }, motivo,
      el("button", { type: "button", ao_clicar: () => concluir("atendido") }, "Atendido"),
      el("button", { type: "button", classe: "fantasma", ao_clicar: () => concluir("negado_com_motivo") }, "Negar com motivo"));
  };
  mostrar(el("h1", {}, "Pedidos LGPD em aberto"), aviso(msg, eErro ? undefined : "ok"),
    el("p", { classe: "apagado pequeno" }, "Prazo da declaração completa: 15 dias (LGPD, art. 19, II). Negar exige o motivo, ",
      "que vai para o titular (ex.: guarda obrigatória por lei ou para defesa em processo — art. 16). ",
      "No pedido de compartilhamento, atender exige dizer com quem (art. 18, VII). O bloqueio não muda nada sozinho: ",
      "suspenda o que for decidido e responda."),
    d.pedidos.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Tipo"), el("th", {}, "Recebido"),
      el("th", {}, "Responder até"), el("th", {}, "Detalhe"), el("th", {}, ""))),
      el("tbody", {}, d.pedidos.map((p) => el("tr", {}, el("td", {}, PEDIDO[p.tipo] || p.tipo), el("td", {}, data(p.recebido_em)),
        el("td", {}, p.atrasado ? el("span", { classe: "selo urgente" }, `ATRASADO · ${data(p.responder_ate)}`) : data(p.responder_ate)),
        el("td", {}, p.detalhe || "—"), el("td", {}, acoes(p)))))) : el("p", { classe: "apagado" }, "Nenhum pedido em aberto."));
}

// ------------------------------------------------------------------ navegação
function rotaDeFora(h) {
  const m = h.match(/^#\/redefinir\/([A-Za-z0-9_-]{20,100})$/);
  if (m) { telaRedefinir(m[1]); return true; }
  const cc = h.match(/^#\/confirmar-cadastro\/([A-Za-z0-9_-]{20,100})$/);
  if (cc) { telaConfirmarCadastro(cc[1]); return true; }
  if (h === "#/primeiro-acesso") { telaPrimeiroAcesso(); return true; }
  if (h === "#/cadastro") { telaCadastro(); return true; }
  if (h === "#/esqueci") { telaEsqueci(); return true; }
  return false;
}

async function rotear() {
  const h = location.hash || "#/";
  if (!EU) { if (!rotaDeFora(h)) telaEntrar(); return; }
  if (h.startsWith("#/redefinir/") && rotaDeFora(h)) return;
  if (EU.trocar_senha) return telaTrocarSenha();
  if (EU.cadastrar_segundo_fator) return telaCadastrarFator();
  if (h === "#/conta") return telaConta();
  if (EU.papel === "cliente") {
    if (h === "#/novo") return telaNovoCaso();
    const sv = h.match(/^#\/novo\/([a-z_]{2,40})$/);
    if (sv) return telaNovoCaso(null, sv[1]);
    const mc = h.match(/^#\/meu-caso\/([0-9a-f-]+)$/);
    if (mc) return telaMeuCaso(mc[1]);
    return telaCliente();
  }
  const m = h.match(/^#\/caso\/([0-9a-f-]+)$/);
  if (m) return telaCaso(m[1]);
  if (h === "#/painel" && EU.papel === "admin") return telaPainel();
  if (h === "#/agenda" && daEquipe()) return telaAgenda();
  if (h === "#/intimacoes" && daEquipe()) return telaIntimacoes();
  if (h === "#/usuarios" && EU.papel === "admin") return telaUsuarios();
  if (h === "#/lgpd" && EU.papel === "admin") return telaPedidosLgpd();
  return telaCasos();
}

const daEquipe = () => !!EU && ["admin", "advogado", "assistente"].includes(EU.papel);

function atualizarMenu() {
  const pronto = EU && !EU.trocar_senha && !EU.cadastrar_segundo_fator;
  document.getElementById("menu").hidden = !EU;
  document.getElementById("quem").textContent = EU ? `${EU.nome} (${EU.papel})` : "";
  document.getElementById("menu-casos").hidden = !pronto || EU.papel === "cliente";
  document.getElementById("menu-agenda").hidden = document.getElementById("menu-intimacoes").hidden = !pronto || !daEquipe();
  if (pronto) contarIntimacoes();
  document.getElementById("menu-meus").hidden = !pronto || EU.papel !== "cliente";
  document.getElementById("menu-conta").hidden = !pronto;
  for (const x of ["menu-painel", "menu-usuarios", "menu-lgpd"]) document.getElementById(x).hidden = !pronto || EU.papel !== "admin";
  document.getElementById("b-guia").hidden = !pronto;
  if (!pronto) document.getElementById("guia").hidden = true;
}

async function iniciar() {
  let estado;
  try { estado = await api("GET", "/api/auth/estado"); } catch (e) { return mostrar(erro(e)); }
  EU = estado.usuario;
  PRIMEIRO_PENDENTE = !!estado.primeiro_acesso_pendente;
  atualizarMenu();
  if (!EU) {
    if (rotaDeFora(location.hash)) return;
    return telaEntrar();
  }
  const pronto = !EU.trocar_senha && !EU.cadastrar_segundo_fator;
  if (pronto && EU.papel !== "cliente") {
    try { AREAS = Object.fromEntries((await api("GET", "/api/areas")).areas.map((a) => [a.codigo, a.nome])); } catch { AREAS = {}; }
  }
  if (pronto && EU.papel === "cliente") {
    try { AREAS_CLIENTE = Object.fromEntries((await api("GET", "/api/triagem/formulario")).areas.map((a) => [a.codigo, a.nome])); }
    catch { AREAS_CLIENTE = {}; }
  }
  await rotear();
  guiaNoPrimeiroAcesso();
}

// ------------------------------------------------------------------ guia de primeiro acesso (sessão 16)
// Pedido do usuário (15/12/2026): "avisos de primeiro acesso para que um iniciante entenda o que é cada botão".
// Aparece sozinho na primeira vez de cada CONTA (sessão 17: a marca fica no servidor, `POST /api/auth/guia-visto`, e
// vale em qualquer navegador); o botão "Guia" reabre. O navegador não guarda nada do guia.
const PASSOS_CASO = "Dentro do caso, de cima para baixo: Triagem (área sugerida e urgência), Falar com o cliente (mensagem pronta para o WhatsApp), Documentos (validar, recusar ou dispensar cada item), " +
  "Relato (com os nomes trocados), Mudar status, Análise (pedir e conferir as fontes), Prazos e cálculos, Processos (DataJud), Certidões, Leis citadas e Histórico. " +
  "O caso passa pelas etapas na ordem, sem pular.";
const PASSO_AGENDA = "Os prazos de todos os casos que você vê, do vencido ao mais distante. O vencido fica no topo até alguém marcar como cumprido. " +
  "Cada prazo tem quem responde por ele e pode ter uma data interna, antes da fatal. Dá para baixar o arquivo para o Google Agenda ou o Outlook.";
const PASSO_INTIMACOES = "O advogado liga a própria OAB, e o sistema lê o Diário de Justiça Eletrônico Nacional por ele. Cada publicação vira prazo na agenda ou é " +
  "marcada como sem prazo. Publicação feita fora desse Diário não aparece aqui.";
const GUIAS = {
  cliente: [
    { titulo: "Bem-vindo", alvo: null, texto: "Aqui você conta o seu caso ao escritório, manda os documentos pedidos e acompanha a situação. Este guia mostra cada parte da tela; dá para pular e rever no botão “Guia”, no topo." },
    { titulo: "Do que você precisa?", alvo: ".servicos", texto: "Escolha o assunto. O caso já chega na equipe certa, com a lista de documentos daquele assunto." },
    { titulo: "Contar com as suas palavras", alvo: 'a[href="#/novo"]', texto: "Não achou o seu assunto? Conte o caso com as suas palavras: a equipe lê e define a área." },
    { titulo: "Meus casos", alvo: "#guia-meus-casos", texto: "A situação de cada caso e quantos documentos obrigatórios ainda faltam. Clique no caso para enviar foto ou arquivo de cada documento." },
    { titulo: "Minha conta", alvo: "#menu-conta", texto: "Os códigos de recuperação da verificação em duas etapas e a sua privacidade (LGPD): o que guardamos, consentimentos e pedidos sobre os seus dados." },
    { titulo: "Sair", alvo: "#sair", texto: "Encerra a sua sessão neste navegador. Use sempre em computador que outras pessoas usam." },
    { titulo: "Pronto", alvo: "#b-guia", texto: "Este botão abre o guia de novo quando quiser." },
  ],
  equipe: [
    { titulo: "Bem-vindo", alvo: null, texto: "Este é o site do escritório. Este guia mostra cada parte da tela; dá para pular e rever no botão “Guia”, no topo." },
    { titulo: "Casos", alvo: "#menu-casos", texto: "A lista dos casos que você pode ver (o advogado vê os da área dele). Abrir um caso fica registrado." },
    { titulo: "A lista", alvo: "#guia-lista-casos", texto: "Cada linha mostra o número, a área, a etapa e a urgência. 🔔 quer dizer andamento novo num processo do caso. Clique na linha para abrir." },
    { titulo: "Dentro do caso", alvo: null, texto: PASSOS_CASO },
    { titulo: "Agenda", alvo: "#menu-agenda", texto: PASSO_AGENDA },
    { titulo: "Intimações", alvo: "#menu-intimacoes", texto: PASSO_INTIMACOES },
    { titulo: "Minha conta", alvo: "#menu-conta", texto: "Gere códigos novos de recuperação da verificação em duas etapas, se gastou ou perdeu os antigos." },
    { titulo: "Sair", alvo: "#sair", texto: "Encerra a sua sessão neste navegador." },
    { titulo: "Pronto", alvo: "#b-guia", texto: "Este botão abre o guia de novo quando quiser." },
  ],
  admin: [
    { titulo: "Bem-vindo", alvo: null, texto: "Você é o administrador do escritório. Este guia mostra cada parte da tela; dá para pular e rever no botão “Guia”, no topo." },
    { titulo: "Casos", alvo: "#menu-casos", texto: "Todos os casos do escritório. Abrir um caso fica registrado na auditoria." },
    { titulo: "Cópia de segurança", alvo: "#guia-copias", texto: "O site faz uma cópia ao abrir e a cada 24 horas; “Fazer agora” faz outra na hora. Uma vez por mês, ele restaura a mais nova num lugar à parte para provar que ela abre." },
    { titulo: "Exemplos de demonstração", alvo: ".exemplos", texto: "Carrega casos fictícios, em todas as etapas, com contas de exemplo, para conhecer o site. O mesmo botão apaga tudo depois." },
    { titulo: "A lista", alvo: "#guia-lista-casos", texto: "Cada linha mostra o número, a área, a etapa e a urgência. 🔔 quer dizer andamento novo num processo do caso. Clique na linha para abrir." },
    { titulo: "Dentro do caso", alvo: null, texto: PASSOS_CASO },
    { titulo: "Agenda", alvo: "#menu-agenda", texto: PASSO_AGENDA },
    { titulo: "Intimações", alvo: "#menu-intimacoes", texto: PASSO_INTIMACOES },
    { titulo: "Painel", alvo: "#menu-painel", texto: "O que atrasou, os casos parados e quem está com cada prazo. Só o administrador vê." },
    { titulo: "Usuários", alvo: "#menu-usuarios", texto: "Crie as contas da equipe e escolha o papel de cada pessoa (advogado, assistente, contador, cartório)." },
    { titulo: "Pedidos LGPD", alvo: "#menu-lgpd", texto: "Os pedidos dos clientes sobre os próprios dados que ainda estão em aberto." },
    { titulo: "Minha conta", alvo: "#menu-conta", texto: "Gere códigos novos de recuperação da verificação em duas etapas, se gastou ou perdeu os antigos." },
    { titulo: "Sair", alvo: "#sair", texto: "Encerra a sua sessão neste navegador." },
    { titulo: "Pronto", alvo: "#b-guia", texto: "Este botão abre o guia de novo quando quiser." },
  ],
};
const grupoDoGuia = () => (!EU ? null : EU.papel === "cliente" ? "cliente" : EU.papel === "admin" ? "admin" : "equipe");
let guiaPasso = 0;

function guiaLimpar() { for (const x of document.querySelectorAll(".guia-alvo")) x.classList.remove("guia-alvo"); }

function guiaDesenhar() {
  const passos = GUIAS[grupoDoGuia()];
  const p = passos[guiaPasso];
  document.getElementById("guia-contagem").textContent = `Passo ${guiaPasso + 1} de ${passos.length}`;
  document.getElementById("guia-titulo").textContent = p.titulo;
  document.getElementById("guia-texto").textContent = p.texto;
  document.getElementById("guia-voltar").disabled = guiaPasso === 0;
  document.getElementById("guia-proximo").textContent = guiaPasso === passos.length - 1 ? "Concluir" : "Próximo";
  guiaLimpar();
  const alvo = p.alvo && document.querySelector(p.alvo);
  if (alvo && alvo.offsetParent !== null) {
    alvo.classList.add("guia-alvo");
    alvo.scrollIntoView({ block: "center" });
  }
  document.getElementById("guia").focus({ preventScroll: true });
}

function abrirGuia() {
  if (!GUIAS[grupoDoGuia()]) return;
  guiaPasso = 0;
  const principal = EU.papel === "cliente" ? "#/" : "#/casos";
  const mostrarGuia = () => { document.getElementById("guia").hidden = false; guiaDesenhar(); };
  if (location.hash !== principal && !(principal === "#/" && location.hash === "")) {
    // o guia fala da tela principal: vai até ela e espera a lista chegar
    location.hash = principal;
    setTimeout(mostrarGuia, 600);
  } else mostrarGuia();
}

function fecharGuia() {
  document.getElementById("guia").hidden = true;
  guiaLimpar();
  if (EU && !EU.guia_visto) {
    EU.guia_visto = true;   // não reabre nesta visita, mesmo se o pedido falhar (na próxima entrada tenta de novo)
    api("POST", "/api/auth/guia-visto").catch(() => { /* sem rede: aparece de novo na próxima entrada */ });
  }
}

function guiaNoPrimeiroAcesso() {
  const pronto = EU && !EU.trocar_senha && !EU.cadastrar_segundo_fator;
  try { for (const g of ["cliente", "equipe", "admin"]) localStorage.removeItem(`juridico.guia.${g}.v1`); } catch { /* sem armazenamento */ }   // marca antiga (sessão 16)
  if (pronto && !EU.guia_visto) abrirGuia();
}

document.getElementById("b-guia").addEventListener("click", abrirGuia);
document.getElementById("guia-voltar").addEventListener("click", () => { guiaPasso = Math.max(0, guiaPasso - 1); guiaDesenhar(); });
document.getElementById("guia-proximo").addEventListener("click", () => {
  if (guiaPasso === GUIAS[grupoDoGuia()].length - 1) return fecharGuia();
  guiaPasso += 1;
  guiaDesenhar();
});
document.getElementById("guia-pular").addEventListener("click", fecharGuia);
document.getElementById("guia").addEventListener("keydown", (ev) => { if (ev.key === "Escape") fecharGuia(); });

window.addEventListener("hashchange", rotear);
document.getElementById("sair").addEventListener("click", async () => {
  try { await api("POST", "/api/auth/sair"); } catch { /* sessão já encerrada */ }
  sessionStorage.removeItem("chave");
  EU = null;
  document.getElementById("menu").hidden = true;
  document.getElementById("guia").hidden = true;
  guiaLimpar();
  history.replaceState(null, "", "#/");
  telaEntrar();
});
// 20/12/2026 (pedido do usuário): a apresentação (apresentacao.js) abre toda vez que o site abre; "Entrar" chama iniciar().
if (typeof apresentar === "function" && document.body.classList.contains("apresentando")) apresentar(iniciar);
else iniciar();
