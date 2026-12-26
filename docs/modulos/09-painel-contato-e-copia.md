# Módulo 9 — Painel do escritório, contato pronto e a cópia que se prova

Sessão 30 (26/12/2026). Três peças pequenas para quem cuida do escritório. Nenhuma manda dado para fora sozinha.

## O painel (só o administrador)

Menu **Painel**. Usa só o que o banco já grava, e os casos de exemplo ficam de fora.

| Número | O que conta |
|---|---|
| Prazos vencidos em aberto | Passaram do dia, e ninguém marcou como cumprido. |
| Prazos sem responsável | Ninguém foi escolhido, e o caso não tem advogado (ou ele saiu). |
| Cumpridos em dia | Marcados até o dia do vencimento, nos últimos 90 dias. Quem cumpre e só marca depois aparece como atrasado. |
| Casos parados | Em aberto e sem movimento há mais de 15 dias. Movimento é mudança de etapa, documento, prazo, publicação tratada ou mensagem ao cliente. Abrir o caso não conta. |
| Até a primeira resposta | A mediana, da criação do caso até a primeira mensagem do advogado pelo sistema. Conversa por fora não aparece. |

Abaixo, quem está com cada prazo, os 20 casos parados há mais tempo e os casos em aberto por área.

## Falar com o cliente

Dentro do caso, em **Falar com o cliente**:
1. "Ver o contato do cliente" mostra o nome e o telefone. O pedido fica registrado, como abrir o caso.
2. A pessoa escolhe a mensagem (pedir documentos, marcar conversa, avisar que há resposta) e muda o texto se quiser.
3. "Abrir no WhatsApp" abre o link oficial (`wa.me`) com o texto pronto. **Quem envia é a pessoa.**

O texto pronto leva o primeiro nome, o número interno e quem está falando, nunca o assunto do caso. O sistema não guarda a conversa nem sabe se a mensagem foi enviada. Telefone sem DDD não gera link:
o sistema não adivinha o número.

## A cópia de segurança que se prova

Uma vez por mês, e no botão **Provar agora**, a cópia mais nova é restaurada numa pasta à parte e conferida:
1. o banco está íntegro e passa para a versão de hoje;
2. as chaves abrem;
3. cada dado cifrado e cada documento abre, e o documento é igual ao que foi enviado;
4. a auditoria confere.

A pasta à parte é apagada no fim, e a cópia não é alterada. Se a prova automática falhar, os administradores recebem um e-mail, e ela é refeita no dia seguinte.

**O que a prova não garante:** que a cópia abre em outro computador. No Windows, as chaves são da conta que as criou.

## Onde está
`casos_de_uso/painel.py`, `casos_de_uso/contato.py`, `dominio/telefone.py`, `infra/prova_da_copia.py`, `web_simples/app.js` (`telaPainel`, `blocoContato`, `blocoCopias`). Testes em
`tests/test_painel_contato_e_prova.py`.

## Perguntas para o advogado
1. Quinze dias sem movimento é o limite certo para chamar um caso de parado?
2. A equipe deve ver o nome do cliente sempre, ou só quando pede, como hoje?
3. As três mensagens prontas servem? Falta alguma?
