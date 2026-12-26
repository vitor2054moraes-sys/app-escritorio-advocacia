# LGPD e segurança — o que o sistema faz e o que falta decidir

> **Rascunho técnico (28/11/2026) para revisão do advogado responsável.** Os artigos citados foram conferidos na base
> local da Lei 13.709/2018 (`repos/juridico/advocacia-aberta/.../lei_lgpd.json`); resoluções da ANPD **não** estão nessa
> base e aparecem marcadas "a conferir". As decisões jurídicas ficam com o escritório.

Referências usadas (baixadas do GitHub em `repos/seguranca/`, só leitura, fora do git):
OWASP ASVS 5.0 (capítulos V3, V6, V7 e V14), OWASP Cheat Sheets (Authentication, Multifactor Authentication, Forgot
Password, Session Management, Password Storage, User Privacy Protection) e o Checklist-LGPD
(LGPD-GDPR-Grupo-de-Estudo, MIT).

## 1. Registro das operações de tratamento (art. 37)

| Operação | Dados | Finalidade | Base legal (a confirmar) | Onde fica | Guarda |
|---|---|---|---|---|---|
| Cadastro e acesso do cliente | nome, CPF/CNPJ, e-mail, telefone, senha (resumo) | atendimento jurídico | art. 7º, V e VI | `clientes` — cifrados (DPAPI); busca por HMAC | [prazo do escritório] |
| Relato e documentos do caso | texto e arquivos, pode haver dado sensível | atendimento jurídico | art. 7º, VI; art. 11, II, "d" | cifrados, pasta local fora do OneDrive | [prazo do escritório] |
| Análise por IA | relato PSEUDONIMIZADO | rascunho para o advogado | consentimento (art. 7º, I; art. 8º) | `consentimentos` (finalidade `analise_por_ia`) | enquanto o caso durar |
| Monitoramento do caso (módulo 7) | número do processo e andamentos; certidões (tipo, resultado, datas e "de quem é"); artigos de lei citados (dado público) | atendimento jurídico | art. 7º, VI | `monitoramentos` e `certidoes` (número, andamentos e "de quem é" cifrados), `leis_vigiadas`, `alertas` (sem dado pessoal); o e-mail do alerta vai só à equipe, sem o nome do cliente | [prazo do escritório] |
| Intimações do DJEN (módulo 8) | publicação oficial: processo, órgão, classe e texto, que pode trazer nome de parte | atendimento jurídico e cumprimento de prazo | art. 7º, VI | `intimacoes` (cifrado; a lista das partes não é guardada). Sai para o CNJ só o número da OAB, o estado e o período, quando o próprio advogado liga | [prazo do escritório] |
| Resumo da manhã (módulo 8) | número interno do caso, área, datas e nome de quem responde; nada do cliente | cumprimento de prazo | art. 7º, VI | `resumos_diarios` (só quem ligou e o dia do último). O e-mail passa pelo provedor do escritório | não guarda o texto |
| Contato pelo WhatsApp (módulo 9) | nome e telefone do cliente, mostrados quando alguém da equipe pede | atendimento jurídico | art. 7º, V e VI | nada novo é guardado, só o registro de quem pediu (`acessos`). Quem abre o link leva o telefone e o texto para o WhatsApp, por ação própria | — |
| Contas da equipe | nome, e-mail, OAB | controle de acesso e sigilo | art. 7º, II e V | `usuarios` | enquanto a pessoa trabalhar no escritório |
| Auditoria e acessos | ids, ações, datas — sem dado pessoal em claro | segurança (art. 46) e prova | art. 7º, II e VI | `auditoria` (encadeada por HMAC), `acessos` | [prazo do escritório] |

## 2. Direitos do titular — como o sistema atende

| Direito | Lei | No sistema |
|---|---|---|
| Informação clara sobre o tratamento | art. 9º | `web_simples/termo.html` (versão gravada no aceite) |
| Confirmação e acesso simplificado, na hora | art. 18, I e II; art. 19, I | "Minha conta" → `GET /api/eu/dados` |
| Declaração completa em até 15 dias | art. 19, II | pedido "acesso" → `responder_ate` = +15 dias; atrasado aparece em vermelho para o admin |
| Cópia eletrônica integral | art. 19, § 3º | `GET /api/eu/exportar` (JSON) |
| Correção | art. 18, III | pedido "correcao" (o texto vai cifrado) |
| Anonimização / eliminação | art. 18, IV e VI; art. 16 | pedido "exclusao": o escritório ATENDE (a conta é anonimizada) ou NEGA COM MOTIVO (ex.: guarda obrigatória) |
| Portabilidade | art. 18, V | pedido "portabilidade" + o JSON exportado |
| Bloqueio | art. 18, IV | pedido "bloqueio" (sessão 18): sem efeito automático; o escritório decide o que suspender e responde |
| Com quem compartilhamos | art. 18, VII | pedido "compartilhamento" (sessão 18): atender exige a resposta, que vai para o titular |
| Revogar o consentimento | art. 8º, § 5º; art. 18, IX | botão "Retirar o consentimento da análise por IA" (vale dali em diante) |

O consentimento do **atendimento jurídico** não se retira por botão: a base legal não é só o consentimento e encerrar o
atendimento é decisão com o escritório — o caminho é o pedido de exclusão.

## 3. Segurança (art. 46) — controles e a referência OWASP ASVS 5.0

| Controle | ASVS |
|---|---|
| Senha de 12 a 128 caracteres, sem regra de composição, recusa senha comum e com o nome/e-mail; scrypt N=2^17 | 6.2.1, 6.2.5, 6.2.9, 6.2.11 |
| **Segundo fator obrigatório para toda conta** (TOTP RFC 6238, QR code, código de uso único, hora do servidor) | 6.3.3, 6.5.1, 6.5.3, 6.5.5, 6.5.8 |
| 10 códigos do aplicativo errados SEGUIDOS bloqueiam o TOTP (o contador só zera com acerto); o de recuperação desbloqueia; aviso a cada "senha certa + código errado" (1 por janela) | 6.3.1, 6.3.5 |
| 10 códigos de recuperação de 120 bits, uso único, só o HMAC no banco | 6.5.2, 6.5.4 |
| Desafio do login amarrado à conta, 5 min, 5 tentativas; limite por conta e geral | 6.3.1, 6.6.2, 6.6.3 |
| Login, cadastro e "esqueci" não revelam se a conta existe (resposta igual; as mensagens saem por uma fila, fora do tempo da resposta) | 6.3.8 |
| Cadastro do cliente só vira conta pelo link mandado ao e-mail digitado (prova de posse); documento repetido avisa o e-mail JÁ cadastrado do dono | 6.4.1 |
| Links das mensagens com endereço FIXO do app (nunca a porta do cabeçalho Host) | 14.2.1 |
| "Esqueci a senha": link aleatório de 256 bits, uso único, 30 min; NÃO desliga o segundo fator | 6.4.1, 6.4.3 |
| Avisos por e-mail: senha redefinida, fator ativado/zerado, código de recuperação usado, código errado várias vezes | 6.3.5, 6.3.7 |
| O admin não escolhe a senha de ninguém (gera provisória aleatória, troca obrigatória) | 6.4.6 |
| Perdeu o fator: código de recuperação, ou o admin zera DEPOIS de conferir a identidade pessoalmente | 6.4.4, 6.5.6 |
| Sessão: token de 256 bits + chave de pedido; inatividade 30 min; máximo 12 h; nova sessão a cada login e ao ativar o segundo fator | 7.2.3, 7.2.4, 7.3.1, 7.3.2 |
| Login pela metade (desafio) morre na troca/redefinição de senha, provisória nova, fator zerado e desativação | 7.4.1 |
| Trocar senha / ativar fator derruba as outras sessões; desativar a conta derruba todas | 7.4.2, 7.4.3 |
| Trocar os códigos de recuperação pede a senha E o código do aplicativo | 7.5.1 |
| CSP sem fonte externa, `X-Frame-Options`, `nosniff`, `no-store` na API, anti-CSRF (cabeçalho + Sec-Fetch-Site) | 3.4, 3.5 |
| Dados pessoais cifrados em repouso; nada de dado pessoal no log nem na auditoria | 14.2 |

Desvios conhecidos (documentados): o TOTP aceita ±1 passo de 30 s (celular com o relógio um pouco errado) — o código
continua de uso único; não há conferência de senhas vazadas por serviço externo (HIBP), porque nada sai do computador;
o link de "esqueci a senha" leva o token no `#` da URL (o `#` não vai ao servidor nem ao log, a política de referência é
`no-referrer` e a tela tira o token da barra e do histórico assim que abre — ASVS 14.2.1 pede URL sem dado sensível).

### Riscos que ficam (revisão ECC de 01/12/2026) — conhecidos e aceitos por enquanto

- **Quem controla uma caixa de e-mail** e confirma um cadastro com o CPF de outra pessoa descobre se ela já tem conta
  (o cadastro é recusado). Freio: limite de tentativas, aviso ao e-mail do dono do documento, e o vínculo da conta com
  CASOS é feito pelo escritório depois de conferir a identidade (módulo 1) — o documento digitado é declaração.
- **Conta sem o segundo fator cadastrado** (cliente recém-criado, membro que ainda não cadastrou, fator zerado) fica só
  com a senha até cadastrar: quem tiver a senha nesse intervalo cadastra o próprio celular. Falta decidir um prazo.
- **O administrador** pode gerar senha provisória e zerar o fator de alguém da equipe e, com isso, entrar como a
  pessoa (decisão do usuário: acesso total). Freios: aviso à pessoa, auditoria encadeada, e o fator de OUTRO
  administrador só se zera pela linha de comando, no computador do app.
- **Caixa de saída local** (sem SMTP): as mensagens ficam em texto claro por até 7 dias (é para ler e clicar).
- **Modelo do consentimento:** o aceite do atendimento jurídico está gravado como "consentimento", mas a base legal
  do atendimento é contrato/exercício de direitos (art. 7º, V e VI). Os pedidos do art. 18, IV (bloqueio) e VII
  (com quem compartilhamos) entraram na sessão 18 (migração 0014).
- **Termo em rascunho:** o cadastro avisa que o termo ainda é rascunho; não usar com clientes reais antes da aprovação.

## 4. Incidente de segurança (art. 48)

1. Conter: parar o app (`Ctrl+C`), desconectar o computador da rede se houver suspeita de invasão.
2. Conferir a auditoria: `python -m juridico auditoria` (cadeia quebrada = alteração ou apagamento).
3. Avaliar se há risco ou dano relevante aos titulares; se houver, comunicar a ANPD e os titulares com o conteúdo do
   art. 48, § 1º (natureza dos dados, titulares, medidas de segurança, riscos, motivos da demora, medidas adotadas).
   Prazo: o da regulamentação da ANPD — **a conferir** (Resolução CD/ANPD nº 15/2024).
4. Registrar tudo (o que aconteceu, quando, o que foi feito) — o registro é prova do cumprimento.

## 5. Ferramentas de varredura (código aberto do GitHub, já instaladas no computador)

`python tools/varredura.py` roda: **gitleaks** (segredo esquecido no git), **Semgrep** (padrões inseguros no Python e
no JavaScript) e **Trivy** (vulnerabilidade conhecida nas dependências fixadas). O relatório sai em `.tmp/varredura/`.

## 6. O que falta decidir (escritório)

- Prazo de guarda dos dados e dos casos depois do fim do atendimento (art. 16, I).
- Na exclusão atendida: o que acontece com o que está DENTRO dos casos (relato, documentos, análises) — hoje só a conta
  é anonimizada; os casos seguem a regra de guarda que o advogado definir.
- Quem é o encarregado (art. 41) e o contato público dele; nome do escritório e OAB no termo.
- Fornecedor de IA e o mecanismo da transferência internacional (art. 33) antes de ligar a análise por IA (módulo 3).
- Texto final do termo (`web_simples/termo.html`, hoje "2026-11-28-rascunho"): mudar a versão faz os próximos aceites
  gravarem a versão nova.
