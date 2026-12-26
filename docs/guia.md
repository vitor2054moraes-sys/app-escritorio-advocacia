# App de Advocacia — guia de uso e de cada módulo

Visão geral e destaques técnicos: [README](../README.md).

Software para escritórios de advocacia no Brasil. Ele recebe o relato do cliente, identifica a área do direito, pede
os documentos certos, pesquisa fontes verificadas e entrega ao advogado uma resposta objetiva em JSON. O advogado
revisa e aprova antes de qualquer envio ao cliente.

**Estado:** módulos 0 a 5 prontos (base, triagem, coleta por foto, análise da IA em versão mínima, revisão pelo
advogado, prazos e cálculos) e o módulo 7 (processos do caso no DataJud, certidões e leis citadas), com a tela em `web_simples/`. O resumo e os destaques estão no [README](../README.md).
**Atalho:** `.\criar_atalho.ps1` põe "App de Advocacia" na Área de Trabalho e no Menu Iniciar (abre o site sem janela).

O plano está em [plano.md](plano.md); o que foi feito em cada módulo fica em [modulos/](modulos/).

## Como rodar e testar

```powershell
# uma vez: o ambiente Python do projeto (versões fixas)
py -3.12 -m venv "$env:USERPROFILE\.venvs\app-advocacia"
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m pip install -r requirements-dev.txt -c requirements-travado.txt

# testes: rascunhos + suíte com cobertura mínima de 80%
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" tools\ci.py

# subir o servidor (só neste computador): http://127.0.0.1:8790
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico app
# conferir a cadeia da auditoria
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico auditoria
# perdeu o celular e os códigos de recuperação (só neste computador)
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico zerar-segundo-fator --email voce@exemplo
# varredura de segurança (gitleaks, Semgrep, Trivy já instalados) — relatório em .tmp\varredura\
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" tools\varredura.py
# demonstração com dados FICTÍCIOS (http://127.0.0.1:8791) e o código do 2º fator dela
.\demo.ps1
.\demo.ps1 codigo
# exemplos de demonstração NO SITE REAL (também pelo botão em Casos), o código do 2º fator deles e apagar depois
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico exemplos
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico codigo-exemplos
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico exemplos --apagar
# cópia de segurança agora (o site também faz uma ao subir e a cada 24 h)
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico copia
# medidas do piloto (docs/piloto.md): tempo por etapa, afirmações, revisões e tokens, sem dado pessoal; só lê o banco
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico piloto --demo
& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico piloto --exemplos excluir --desde 2027-01-01 --saida piloto.md
```

**Exemplos no site real** (sessão 08): em **Casos**, o administrador carrega ou apaga os exemplos de demonstração.
- São 13 casos fictícios, numerados de EXEMPLO-01 a EXEMPLO-13, em etapas diferentes.
- Vêm 2 advogados de exemplo, sem áreas: veem só os casos deles.
- Vem 1 cliente de exemplo, com 3 casos e fotos de documentos lidas pelo OCR.
- Os logins ficam em `%LOCALAPPDATA%\AppAdvocacia\exemplos-acesso.txt`.
- Apagar tira tudo; a auditoria, que é encadeada, continua registrando que existiram.

**Cópia de segurança** (sessão 08): banco conferido, documentos cifrados e chaves em
`%LOCALAPPDATA%\AppAdvocacia\copias`.
- Guarda as 14 cópias mais novas; faz uma ao subir o site, outra a cada 24 h e uma antes de atualizar o banco para uma versão nova.
- Uma vez por mês, a mais nova é restaurada numa pasta à parte e conferida ([detalhes](modulos/09-painel-contato-e-copia.md)).
- Só abre neste computador e nesta conta do Windows (DPAPI).
- Para restaurar, com o site fechado, copie os arquivos de volta (veja `juridico/infra/copia_seguranca.py`).

**Primeiro acesso:** enquanto não há administrador, a tela "Entrar" mostra o botão **"Primeiro acesso: criar a conta de
administrador"**. Ele abre um formulário com código, nome, e-mail e senha. O código de uso único está em
`%LOCALAPPDATA%\AppAdvocacia\primeiro-acesso.txt`: aperte Windows + R, cole esse caminho e aperte Enter. Ele não aparece
na tela nem na API, e só quem está neste computador consegue ler. Depois de criada a conta, o botão e o arquivo somem. No
1º login, o site pede o cadastro do aplicativo autenticador. Banco, chaves e logs ficam nessa mesma pasta, fora do OneDrive
e do git.

## Módulo 0 — base ([detalhes](modulos/00-base.md))

| Peça | Onde | O que garante |
|---|---|---|
| Fluxo do caso | `juridico/dominio/fluxo.py` + tabela `transicoes_status` | Nenhuma mudança pula etapa; o banco também recusa. Cada etapa tem condição: documentos para a análise, fontes verificadas para aprovar, revisão aprovada para enviar. |
| Papéis e sigilo | `juridico/dominio/papeis.py` | O administrador lê todos os casos (decisão do usuário). Advogado e assistente só veem as áreas deles; toda leitura fica registrada. |
| Contas | `juridico/casos_de_uso/contas.py` | Primeiro acesso por código local; senha provisória trocada no 1º login. O login não revela se a conta existe, e a sessão expira. |
| Auditoria | `juridico/infra/auditoria.py` | Encadeada por HMAC, com a chave no DPAPI: alteração ou apagamento aparece. Não aceita CPF, CNPJ ou e-mail. |
| API | `juridico/api/` | Só 127.0.0.1 e sem CORS. Recusa pedido de outro site e exige o cabeçalho do app em toda escrita. Toda rota declara quem pode usá-la, e o app não sobe se faltar. |

## Módulo 1 — triagem ([detalhes](modulos/01-triagem.md))

| Peça | Onde | O que garante |
|---|---|---|
| Classificação da área | `juridico/dominio/triagem.py` → `classificar_area` | Palavras-chave do `docs/areas.json` (palavra inteira; marcadores não contam), com a confiança. Os 12 casos fictícios caem na área certa. Sem área clara, a equipe decide. |
| Urgência | `detectar_urgencia` | Regras 7 e 9: prisão, liminar, violência doméstica, audiência ou prazo perto → urgente; na dúvida sobre a data, urgente e "conferir na calculadora". |
| Pseudonimização | `pseudonimizar` | CPF, CNPJ, e-mail, telefone, processo, placa, CEP e os nomes listados pelo cliente viram marcadores; o mapa fica cifrado. |
| O caso entra | `juridico/casos_de_uso/triagem.py`, telas `#/novo` e `#/meu-caso/…` | Uma transação: caso, relato cifrado, cópia pseudonimizada, triagem, histórico e o checklist da área. O cliente vê status e checklist, nunca a análise. 5 casos por dia. |
| Equipe | caso → "Triagem" | Palavras achadas, urgência, "Definir a área" (com motivo) e o selo "identidade conferida". |

## Módulo 2 — coleta por foto e serviços por área ([detalhes](modulos/02-coleta.md))

| Peça | Onde | O que garante |
|---|---|---|
| Serviços | `docs/servicos.json` (rascunho), painel `#/` | O cliente escolhe o assunto, e o caso abre na área com o checklist dela. Se o classificador discordar, a equipe confirma ou troca a área. |
| Foto do documento | `#/meu-caso/…` → "Fotografar ou enviar" | Câmera ou arquivo (JPEG, PNG, PDF até 10 MB). O arquivo é guardado cifrado, com nome opaco, fora do OneDrive. |
| Leitura e identificação | `infra/ocr_windows.py`, `dominio/identificacao.py` | OCR do próprio Windows, sem instalar nada e sem cópia em claro no disco. Identifica o tipo do documento e confere o CPF/CNPJ com o cadastro pelo HMAC. |
| Conferência da equipe | caso → "Documentos" | Texto lido, foto, validar, recusar (o motivo vai ao cliente) e dispensar (só o advogado). Com os obrigatórios validados, o caso avança sozinho. |

## Módulo 7 (parte 1) — processos do caso no DataJud ([detalhes](modulos/07-processos.md))

| Peça | Onde | O que garante |
|---|---|---|
| Número do processo | caso → "Processos (DataJud)", `dominio/processos.py` | Dígitos do CNJ conferidos aqui; tribunal tirado do número (TJs, TRFs, TRTs, STJ, TST). Número errado não sai do computador. |
| Consulta | `infra/datajud.py`, fila em segundo plano | Uma ao cadastrar e uma por dia. Vai só o número. Chave pública do CNJ em `DATAJUD_API_KEY` no `.env` local; `JURIDICO_DATAJUD=gravado` usa dados fictícios. |
| Resultado e alerta | `casos_de_uso/processos.py` | Resultado cifrado no caso. Andamento novo vira selo na lista e aviso no caso, só para a equipe. Parar de acompanhar guarda os dados; remover apaga tudo. |

## Módulo 7 (parte 2) — certidões e leis citadas ([detalhes](modulos/07-certidoes-e-leis.md))

| Peça | Onde | O que garante |
|---|---|---|
| Certidões | caso → "Certidões", `casos_de_uso/monitoramento.py` | A validade é a que a equipe digita. Alerta 15 dias antes, no caso, na lista e por e-mail para a equipe. Renovar troca a velha pela nova; "de quem é" fica cifrado. |
| Leis citadas | caso → "Leis citadas", `infra/leis.py` | Cada artigo citado num caso aberto é lido toda semana no MCP "leis". Revogado, vetado ou sumido: alerta alto. Redação nova: alerta médio. A primeira leitura é a referência. |
| Alertas | `POST /api/casos/{id}/alertas/{aid}/visto` | Só a equipe vê. "Marcar como visto" registra quem viu. O e-mail não leva o nome do cliente. |

## Contas, segundo fator e LGPD ([detalhes](lgpd.md))

| Peça | Onde | O que garante |
|---|---|---|
| Cadastro do cliente | `contas.py` → `cadastrar_cliente`, tela `#/cadastro` | CPF/CNPJ conferido pelos dígitos; nome, documento, e-mail e telefone cifrados; aceite do termo por finalidade (o de IA é separado e opcional). Não revela quem já é cliente. |
| Esqueci a senha | `pedir_redefinicao` / `redefinir_senha`, telas `#/esqueci` e `#/redefinir/…` | Link de uso único, 30 minutos, pela caixa de saída local (ou e-mail com TLS); derruba as sessões; não desliga o segundo fator. |
| Segundo fator | `segundo_fator.py`, `infra/totp.py` | Obrigatório para todos: aplicativo autenticador (QR code), código de uso único, 10 códigos de recuperação. Avisos por e-mail nas mudanças. |
| Senhas | `infra/senhas.py` | 12 a 128 caracteres, scrypt; recusa as 5000 mais vazadas (SecLists) e senha com o nome/e-mail. |
| Direitos do titular | `privacidade.py`, "Minha conta" e `#/lgpd` | Ver e exportar os dados, retirar o consentimento de IA, pedidos com prazo de 15 dias; exclusão atendida anonimiza a conta. |

## Rascunhos a revisar

| Arquivo | O que é |
|---|---|
| [docs/areas.json](areas.json) | 12 áreas, os documentos de cada uma e as urgências. |
| [docs/fontes.json](fontes.json) | 36 fontes, todas ainda "pendente" de conferência. |
| [docs/modelo_resposta.json](modelo_resposta.json) | O formato da resposta da IA, com um [exemplo](exemplo_resposta.json). |
| [db/schema.sql](../db/schema.sql) | As tabelas, os status e as transições permitidas. |
| [web_simples/termo.html](../web_simples/termo.html) | O termo de privacidade (versão `2026-11-28-rascunho`). |
| [docs/lgpd.md](lgpd.md) | Registro das operações, direitos, controles de segurança e o que falta decidir. |

## Pastas

- `repos/`: repositórios de referência, só leitura e fora do git. A lista está no plano, seção 1.
- `graph/`: o grafo do código (Graphify), gerado de novo a qualquer hora.
