# Módulo 0 — Base

Aprovado pelo usuário em 27/11/2026 ("pode começar pelo módulo zero").

## Objetivo
A fundação que todos os módulos usam:
- servidor e banco;
- o fluxo do caso, sem pular etapa;
- contas e papéis, com acesso negado por padrão e sigilo por área;
- auditoria encadeada;
- os testes com cobertura.

Ainda não há tela; ela entra no módulo 1.

## Entregas
1. **Pacote `juridico/`:**
   - `dominio/` (regras puras): `fluxo.py` (transições e condições de cada etapa) e `papeis.py` (quem é quem);
   - `infra/` (banco SQLite pelo SQLAlchemy, migrações Alembic a partir de `db/schema.sql`, cofre DPAPI, senhas com
     scrypt, auditoria encadeada por HMAC);
   - `casos_de_uso/` (contas, casos e áreas);
   - `api/` (FastAPI: segurança, política de acesso e rotas).
2. **Conta e acesso:**
   - **primeiro administrador** por código local de uso único;
   - o administrador cria os usuários, que recebem uma **senha provisória**, trocada no 1º login;
   - **entrar** sem revelar se a conta existe, com o mesmo limite de tentativas para conta existente ou não;
   - **sessão** em cookie `HttpOnly` + `SameSite=Strict`, expira por inatividade e por tempo total.
3. **Sigilo:**
   - o **administrador não lê casos** (gerencia pessoas);
   - advogado e assistente só veem casos das áreas deles (ou atribuídos a eles);
   - toda leitura de caso fica em `acessos`.
4. **Fluxo:** a mudança de status passa pelo domínio:
   - transição permitida;
   - papel;
   - motivo;
   - condição da etapa (documentos completos, nenhuma afirmação pendente na aprovação, revisão aprovada no envio).

   E pelo banco, que tem chave estrangeira para as transições permitidas. Status e histórico mudam na mesma transação,
   com registro na auditoria.
5. **Auditoria:**
   - só cresce;
   - cada registro tem o HMAC do anterior, então alteração ou apagamento é detectado (`/api/auditoria/verificar`);
   - recusa gravar CPF, CNPJ ou e-mail no detalhe.
6. **CI local:** `tools/ci.py` roda o validador dos rascunhos e o pytest com cobertura mínima de 80%.

## Decisões deste módulo
- Tabelas pelo `db/schema.sql` (referência única). O Alembic aplica esse arquivo na migração inicial e as próximas
  mudanças viram migrações novas. O código usa SQLAlchemy Core sobre as tabelas lidas do banco, sem repetir cada coluna
  em Python.
- Chaves (HMAC da auditoria e dos identificadores) ficam protegidas pelo DPAPI do Windows em
  `%LOCALAPPDATA%\AppAdvocacia\chaves`, fora do OneDrive e do git.
- Porta 8790, só em 127.0.0.1. Sem CORS. Escrita exige o cabeçalho `X-Advocacia-App`, e pedido de outro site é recusado
  (`Sec-Fetch-Site`).
- Toda rota declara o papel exigido. O app **não sobe** se alguma rota de `/api` estiver sem política (negado por
  construção).

## Como testar
- `& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" tools\ci.py`
- Subir: `& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m juridico app` (porta 8790). O código do
  primeiro acesso aparece em `%LOCALAPPDATA%\AppAdvocacia\primeiro-acesso.txt`.

## Revisão (ECC: revisor de código e revisor de segurança, 27/11/2026)
Foram 26 achados no total: 14 do revisor de segurança e 12 do revisor de código, 6 deles iguais entre os dois. Cada
correção tem o seu teste em `tests/test_revisao_m0.py`. Corrigidos:

- **Sessão:**
  - **chave de pedido** por sessão, no cabeçalho `X-Advocacia-Chave`. O cookie de 127.0.0.1 vale para qualquer porta,
    então o cookie sozinho não abre mais a sessão;
  - um novo login no mesmo navegador encerra a sessão anterior.
- **Auditoria:**
  - **âncora** fora do banco (`chaves/auditoria.ancora`, selada e no DPAPI): apagar o fim da cadeia, ou a cadeia
    inteira, passa a ser detectado;
  - a chave só nasce com banco novo; banco com dados e chave sumida = o app não sobe ("restaure a pasta de chaves").
- **Limite de tentativas:**
  - a tentativa é gravada antes do scrypt, na mesma transação que conta (20 pedidos simultâneos = no máximo 5 senhas
    conferidas);
  - teto geral de falhas por minuto;
  - no máximo 4 scrypt ao mesmo tempo;
  - a **troca de senha** também tem limite e, ao estourar, derruba as sessões.
- **Senha provisória** vale 72 h; o administrador gera outra (`POST /api/usuarios/{id}/senha-provisoria`).
- **Primeiro acesso:**
  - pedidos simultâneos com o mesmo código criam um administrador só;
  - código com acento dá 422, não 500.
- **Banco:**
  - `hide_parameters`: erro do banco não leva e-mail, nome nem hash para o log;
  - a leitura não segura a trava de escrita;
  - os hashes de senha são calculados fora das transações.
- **Casos:**
  - a análise só fica "concluída" com toda afirmação verificada (ou com recusa da IA);
  - acesso negado fica na auditoria;
  - mudar status fica em `acessos` como 'editar';
  - o número do caso usa o ano de Brasília e o maior número já usado.
- **Erro 500** sai com os cabeçalhos de segurança. "testserver" só entra na lista de hosts quando o teste pede.
- **Ambiente e dependências:**
  - telemetria do FastAPI desligada de forma explícita;
  - dependências de teste separadas (`requirements-dev.txt`);
  - sem `LOCALAPPDATA` o app recusa subir, em vez de gravar no OneDrive;
  - a guarda de privacidade bloqueia `*.chave`, `*.ancora`, `*.log` e `.local/`.
- **Teste "migrações = schema"** passou a comparar também as regras (CHECK, chaves estrangeiras, unicidade) e os dados
  fixos de status e transições.

**Decisão do usuário (27/11/2026, "tenho acesso total"):**
- o **administrador lê todos os casos**, e cada abertura fica registrada;
- o administrador faz as mudanças operacionais de status;
- os atos de advogado (aprovar, pedir correção, recusar) continuam só com o papel de advogado, porque sem aprovação do
  advogado nada vai ao cliente.

**Limites conhecidos (documentados, não corrigidos):**
- o próprio usuário do Windows dono do DPAPI consegue refazer a auditoria inteira;
- o administrador cria as contas, inclusive as de advogado: a OAB é conferida só no formato, e a conferência no
  cadastro da OAB fica para depois;
- `requirements-travado.txt` ainda sem hashes (`uv pip compile --generate-hashes` fica para o próximo módulo).

**Para o usuário decidir:** caso ainda sem área (triagem) hoje aparece para qualquer advogado do escritório.
