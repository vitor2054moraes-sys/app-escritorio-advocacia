# Módulo 2 — Coleta (fotos de documentos) e serviços por área

Sessão 07 (02/12/2026). Pedido do usuário:
- *"coloque a opção de tirar fotos de documentos para o sistema ler e identificar"*;
- *"adicione um painel ao cliente para acessar um serviço específico"*.

Decisões dele, perguntadas antes de construir (regra do projeto: regra de negócio se pergunta):
- **painel = serviços por área**: o caso já abre na área do serviço, e o escritório confirma a área;
- **quem valida o documento é a equipe**: o sistema lê, sugere o tipo e confere o CPF, mas não valida sozinho.

## Objetivo
1. O cliente escolhe o assunto num **painel de serviços** e conta o caso. O caso nasce na área certa, com o checklist e as
   perguntas dela.
2. No caso, o cliente **fotografa** cada documento ou envia o arquivo. A foto pode vir da câmera do computador; quando o
   site for publicado, também da do celular.
3. O sistema **guarda cifrado**, **lê** (OCR do Windows), **identifica** o tipo e põe o documento no item certo do
   checklist.
4. A equipe vê a leitura e a foto e **valida, recusa ou dispensa** cada item. Com todos os obrigatórios validados, o caso
   segue sozinho para "documentos completos" (regra 10).

## Entregas
| Peça | Onde | O que garante |
|---|---|---|
| Serviços | `docs/servicos.json` (RASCUNHO), `Triagem.formulario` / `enviar_relato(servico=…)`, tela `#/` e `#/novo/<serviço>` | 12 serviços em linguagem simples, um por área. O classificador roda igual. Se concordar com o serviço, a área fica "alta"; se não, "baixa" e a equipe confirma (`POST /casos/{id}/area/confirmar`) ou troca. |
| Trocar a área na coleta | `Triagem.definir_area` | Vale também com o caso aguardando documentos. O checklist da área nova entra; os itens pendentes da antiga saem como "dispensados" ("a área do caso mudou"). |
| OCR do Windows | `juridico/infra/ocr_windows.py` + `juridico/recursos/ocr_windows.ps1` | `Windows.Media.Ocr` e `Windows.Data.Pdf` pelo PowerShell que já vem no Windows: nada instalado. O arquivo vai em base64 pela entrada padrão, sem cópia em claro no disco. Respeita a orientação EXIF da foto. PDF: até 5 páginas. Uma imagem é lida em ~1 s. |
| Identificação | `juridico/dominio/identificacao.py` | Sinais com peso para os 35 tipos do catálogo que têm texto típico ("carteira de identidade", "unidade consumidora", "termo de rescisão"…). Abaixo de 3 pontos não identifica. CPF/CNPJ válidos achados no texto são comparados com o do cadastro pelo HMAC. |
| Envio | `juridico/casos_de_uso/coleta.py` → `enviar`, `POST /api/cliente/casos/{id}/documentos` | Tipo pelos primeiros bytes (JPEG, PNG, PDF), até 10 MB, 60 envios por dia, 120 por caso. Arquivo cifrado (DPAPI) com nome opaco na pasta local `arquivos`. Nome e texto lido também cifrados; SHA-256 do original. Vai para o item que o cliente escolheu ou que a identificação apontou. |
| Conferência | `Coleta.conferir`, `POST /api/casos/{id}/checklist/{item}` | Validar e recusar: advogado, assistente ou administrador da área. Dispensar: só o advogado. O motivo da recusa vai ao cliente, na tela e por mensagem. Os obrigatórios completos fazem o caso avançar sozinho. Recusar um obrigatório de caso completo reabre a coleta, só pelo advogado. |
| Ver o arquivo | `GET /api/casos/{id}/documentos/{doc}/arquivo` | Só a equipe do caso. Cada leitura fica em `acessos` e na auditoria. A integridade (SHA-256) é conferida a cada leitura. |
| O cliente | tela `#/meu-caso/…` | Botão "Fotografar ou enviar", que usa a câmera ou um arquivo; "Enviar" em cada item; a lista do que mandou, com a situação ("aguardando conferência", "recusado: motivo"). Pode apagar o que ainda não foi validado; o arquivo sai do disco. |
| Segurança da página | `api/app.py` | `Permissions-Policy: camera=(self)`: a câmera só para a própria página; microfone e localização continuam desligados. A imagem aparece como `data:`, sem abrir a política para `blob:`. |
| LGPD | `privacidade.py` | A exportação lista os arquivos enviados: nome, tipo, data e como foram identificados. |
| Banco | migração `0007_coleta_servicos` | `casos.servico_codigo`; `triagens.area_classificada(_confianca)`; `documentos.identificado_*`, `documento_confere`, `ocr_paginas`; `documentos_exigidos.conferido_por/em`. |

## O que fica de atenção
- **O texto lido NÃO é pseudonimizado.** Ele é para a equipe conferir. O módulo 3 (IA) não pode mandar esse texto à IA
  sem passar pela pseudonimização e pela conferência, como o relato (regra 12).
- **Celular:** o site só atende este computador (127.0.0.1). A câmera funciona com a webcam. Para o cliente fotografar
  pelo celular, o site precisa ser publicado com HTTPS (decisão de hospedagem pendente).
- **Metadados da foto (EXIF, inclusive GPS de celular):** o arquivo original fica cifrado, sem limpeza. Limpar exige
  regravar a imagem; dá para fazer com o próprio Windows se você quiser.
- PDF malicioso: quem desenha o PDF é o leitor do próprio Windows, limitado a 5 páginas, com o arquivo só em memória.

## Rascunho para o advogado revisar
- `docs/servicos.json`: os títulos e descrições que o cliente vê, e qual área cada serviço abre.

## Como testar
- `& "$env:USERPROFILE\.venvs\app-advocacia\Scripts\python.exe" -m pytest -q tests/test_coleta.py`: 20 testes.
  Inclui um com o OCR de verdade, numa foto e num PDF gerados na hora.
- Na demonstração (`.\demo.ps1`):
  1. entre como cliente e escolha "Problema no trabalho ou demissão";
  2. no caso, "Fotografar ou enviar um documento" (câmera ou arquivo);
  3. entre como administrador → o caso → "Documentos".
