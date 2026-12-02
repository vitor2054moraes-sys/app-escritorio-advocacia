"""Que documento é este? (módulo 2, coleta) — puro. Lê o texto que o OCR tirou da foto e aponta o tipo do catálogo
(`docs/areas.json` → "documentos") e os CPF/CNPJ válidos que aparecem nele.

Cada tipo tem SINAIS com peso (frases que só aquele documento costuma ter pesam mais: "carteira de identidade" 4,
"filiação" 2). Soma-se o peso dos sinais achados (cada sinal conta uma vez); o tipo de maior soma ganha.
- alta: soma ≥ 6 e folga clara sobre o segundo;
- media: soma ≥ 3;
- abaixo de 3: NÃO identifica (a foto vai para a equipe sem palpite).
É PALPITE para a equipe e para pôr o documento no item certo do checklist: quem dá o documento como válido é a equipe
(decisão do usuário, 02/12/2026). "Fotos/vídeos" e "prints de conversa" não têm texto típico: nunca são identificados.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .documentos import cnpj_valido, cpf_valido
from .triagem import normalizar

MINIMO = 3          # abaixo disso, "não identifiquei"
ALTA = 6

SINAIS: dict[str, tuple[tuple[str, int], ...]] = {
    "identidade": (("carteira de identidade", 4), ("registro geral", 3), ("carteira nacional de habilitacao", 4),
                   ("permissao para dirigir", 3), ("passaporte", 3), ("passport", 3), ("filiacao", 2),
                   ("naturalidade", 2), ("orgao expedidor", 2), ("orgao emissor", 2), ("instituto de identificacao", 3),
                   ("secretaria de seguranca publica", 2), ("detran", 2), ("data de nascimento", 1), ("polegar", 2),
                   ("assinatura do titular", 2), ("republica federativa do brasil", 1)),
    "comprovante_residencia": (("conta de energia", 3), ("energia eletrica", 2), ("conta de agua", 3), ("agua e esgoto", 2),
                               ("unidade consumidora", 3), ("kwh", 2), ("leitura atual", 2), ("leitura anterior", 2),
                               ("endereco de instalacao", 3), ("codigo de instalacao", 2), ("conta de telefone", 2),
                               ("vencimento", 1), ("consumo", 1), ("fatura", 1), ("copel", 2), ("enel", 2), ("cemig", 2),
                               ("sabesp", 2), ("sanepar", 2), ("cpfl", 2), ("celesc", 2), ("cedae", 2), ("embasa", 2),
                               ("compesa", 2), ("equatorial", 2), ("neoenergia", 2), ("coelba", 2), ("elektro", 2)),
    "documentos_pj": (("contrato social", 4), ("junta comercial", 3), ("comprovante de inscricao e de situacao cadastral", 4),
                      ("cadastro nacional da pessoa juridica", 3), ("nire", 2), ("estatuto social", 3),
                      ("alteracao contratual", 3), ("capital social", 2), ("socio administrador", 2)),
    "contrato_objeto": (("objeto do contrato", 3), ("clausula", 2), ("contratante", 2), ("contratada", 2),
                        ("contrato", 1), ("testemunhas", 1), ("das partes", 1), ("foro", 1)),
    "comprovantes_pagamento": (("comprovante de pagamento", 4), ("comprovante de transferencia", 4), ("pix", 2),
                               ("id da transacao", 2), ("autenticacao", 2), ("valor pago", 2), ("favorecido", 2),
                               ("linha digitavel", 2), ("pagador", 1), ("recebedor", 1), ("boleto", 1)),
    "nota_fiscal": (("nota fiscal", 4), ("danfe", 4), ("cupom fiscal", 4), ("nf e", 3), ("nfc e", 3),
                    ("chave de acesso", 3), ("documento auxiliar", 2), ("emitente", 1), ("valor total", 1)),
    "protocolos_atendimento": (("numero do protocolo", 3), ("protocolo", 2), ("procon", 3), ("consumidor gov", 4),
                               ("reclamacao", 2), ("ouvidoria", 2), ("sac", 1), ("atendimento", 1)),
    "boletim_ocorrencia": (("boletim de ocorrencia", 5), ("delegacia", 3), ("policia civil", 3),
                           ("natureza da ocorrencia", 3), ("comunicante", 2), ("historico", 1)),
    "ctps": (("carteira de trabalho", 4), ("ctps", 4), ("previdencia social", 2), ("contrato de trabalho", 2),
             ("data de admissao", 2), ("remuneracao especificada", 3), ("admissao", 1), ("empregador", 1), ("cargo", 1)),
    "holerites": (("recibo de pagamento de salario", 5), ("holerite", 4), ("contracheque", 4),
                  ("demonstrativo de pagamento", 4), ("salario base", 3), ("total de vencimentos", 3),
                  ("total de descontos", 3), ("liquido a receber", 3), ("fgts do mes", 3), ("base calc", 2), ("inss", 1)),
    "trct": (("termo de rescisao do contrato de trabalho", 6), ("trct", 5), ("causa do afastamento", 3),
             ("verbas rescisorias", 3), ("data de afastamento", 3), ("aviso previo", 2)),
    "extrato_fgts": (("saldo para fins rescisorios", 4), ("fundo de garantia", 3), ("extrato analitico", 3),
                     ("conta vinculada", 3), ("caixa economica federal", 2), ("fgts", 2), ("jam", 2), ("extrato", 1)),
    "controle_ponto": (("cartao de ponto", 4), ("espelho de ponto", 4), ("registro de ponto", 3), ("horas extras", 2),
                       ("banco de horas", 2), ("jornada", 2), ("entrada", 1), ("saida", 1), ("intervalo", 1)),
    "comprovantes_renda": (("informe de rendimentos", 5), ("comprovante de rendimentos", 4), ("rendimentos tributaveis", 3),
                           ("fonte pagadora", 3), ("imposto sobre a renda retido na fonte", 3)),
    "declaracao_ir": (("declaracao de ajuste anual", 5), ("irpf", 4), ("bens e direitos", 3), ("imposto sobre a renda", 2),
                      ("ano calendario", 2), ("recibo de entrega", 2), ("exercicio", 1), ("pessoa fisica", 1)),
    "certidao_casamento": (("certidao de casamento", 6), ("regime de bens", 3), ("conjuges", 2), ("casamento", 2),
                           ("registro civil das pessoas naturais", 2)),
    "certidao_nascimento_filhos": (("certidao de nascimento", 6), ("avos", 2), ("registro civil das pessoas naturais", 2),
                                   ("nascimento", 1)),
    "certidao_obito": (("certidao de obito", 6), ("causa da morte", 3), ("sepultamento", 3), ("obito", 3),
                       ("falecido", 2), ("declarante", 1)),
    "relacao_bens": (("relacao de bens", 5), ("renavam", 2), ("valor estimado", 1), ("bens", 1), ("veiculo", 1), ("imovel", 1)),
    "cnis": (("cadastro nacional de informacoes sociais", 6), ("cnis", 5), ("extrato previdenciario", 4),
             ("relacoes previdenciarias", 4), ("vinculos", 2), ("remuneracoes", 2), ("nit", 2)),
    "decisao_inss": (("comunicacao de decisao", 5), ("instituto nacional do seguro social", 3), ("indeferido", 3),
                     ("indeferimento", 3), ("agencia da previdencia social", 3), ("deferido", 2), ("requerimento", 2),
                     ("meu inss", 2), ("inss", 2), ("beneficio", 1)),
    "ppp": (("perfil profissiografico previdenciario", 6), ("ppp", 4), ("exposicao a fatores de riscos", 4),
            ("responsavel pelos registros ambientais", 4), ("agente nocivo", 3)),
    "laudos_medicos": (("atestado medico", 4), ("relatorio medico", 4), ("laudo", 3), ("atestado", 3), ("crm", 3),
                       ("cid 10", 3), ("cid", 2), ("diagnostico", 2), ("paciente", 2), ("exame", 1), ("medico", 1)),
    "contrato_locacao": (("contrato de locacao", 6), ("locador", 3), ("locatario", 3), ("imovel locado", 3),
                         ("lei do inquilinato", 3), ("8 245", 3), ("aluguel", 2), ("fiador", 2)),
    "matricula_imovel": (("registro de imoveis", 4), ("oficio de registro", 3), ("averbacao", 3), ("matricula", 2),
                         ("onus", 2), ("transmitente", 2), ("adquirente", 2), ("cartorio", 1)),
    "iptu": (("imposto predial e territorial urbano", 6), ("iptu", 5), ("inscricao imobiliaria", 3), ("valor venal", 3),
             ("prefeitura", 1), ("carne", 1)),
    "certidoes_patrimoniais": (("certidao negativa", 4), ("certidao positiva", 4), ("certidao de distribuicao", 4),
                               ("tabelionato de protesto", 4), ("certidao de onus reais", 4), ("nada consta", 3),
                               ("protesto", 2), ("debitos", 1)),
    "citacao_intimacao": (("oficial de justica", 4), ("fica citado", 4), ("fica intimado", 4), ("carta de citacao", 4),
                          ("citacao", 3), ("intimacao", 3), ("mandado", 3), ("audiencia", 1), ("poder judiciario", 1)),
    "copia_processo": (("peticao inicial", 3), ("processo n", 2), ("autos", 2), ("poder judiciario", 2), ("vara", 2),
                       ("tribunal de justica", 2), ("juiz de direito", 2), ("sentenca", 2), ("despacho", 2), ("pje", 2),
                       ("assinado eletronicamente", 1)),
    "peca_acusatoria": (("queixa crime", 5), ("denunciado", 4), ("incurso nas penas", 4), ("denuncia", 3),
                        ("ministerio publico", 3), ("promotor de justica", 3), ("inquerito policial", 3), ("codigo penal", 2)),
    "cda": (("certidao de divida ativa", 6), ("divida ativa", 4), ("inscricao em divida ativa", 4), ("pgfn", 3),
            ("execucao fiscal", 3), ("procuradoria", 2), ("fazenda publica", 2)),
    "autuacao_fiscal": (("auto de infracao", 5), ("notificacao de lancamento", 5), ("multa de oficio", 3),
                        ("credito tributario", 3), ("receita federal", 2), ("lancamento", 2), ("fiscalizacao", 2),
                        ("impugnacao", 2)),
    "demonstracoes_contabeis": (("balanco patrimonial", 5), ("demonstracao do resultado", 5), ("ativo circulante", 3),
                                ("passivo circulante", 3), ("patrimonio liquido", 3), ("dre", 3), ("crc", 2), ("contador", 1)),
    "ato_administrativo": (("ato administrativo", 4), ("portaria", 3), ("diario oficial", 3), ("processo administrativo", 3),
                           ("exoneracao", 3), ("nomeacao", 3), ("decreto", 2), ("resolucao", 2), ("edital", 2),
                           ("homologacao", 2)),
    "ficha_funcional": (("ficha funcional", 5), ("assentamento funcional", 4), ("matricula funcional", 3),
                        ("cargo efetivo", 3), ("averbacao de tempo", 3), ("servidor", 2), ("lotacao", 2)),
}
# documentos que costumam trazer o CPF/CNPJ do PRÓPRIO cliente: lá, número diferente do cadastro é sinal para a equipe
DO_TITULAR = frozenset({"identidade", "ctps", "cnis", "documentos_pj", "declaracao_ir", "comprovantes_renda", "holerites",
                        "trct", "extrato_fgts"})

_CPF = re.compile(r"(?<![0-9])([0-9]{3})[.\s]?([0-9]{3})[.\s]?([0-9]{3})[\s.-]?([0-9]{2})(?![0-9])")
_CNPJ = re.compile(r"(?<![0-9])([0-9]{2})[.\s]?([0-9]{3})[.\s]?([0-9]{3})[/\s]?([0-9]{4})[\s.-]?([0-9]{2})(?![0-9])")
_SINAIS_NORM = {cod: tuple((normalizar(s).strip(), p) for s, p in sinais) for cod, sinais in SINAIS.items()}


@dataclass(frozen=True)
class Identificacao:
    codigo: str | None                  # None = não identifiquei (pontos abaixo de MINIMO)
    confianca: str | None               # 'alta' | 'media' | None
    pontos: int
    sinais: tuple[str, ...]             # as frases achadas (para a equipe entender o palpite)
    ranking: tuple[tuple[str, int], ...]

    def pontos_de(self, codigo: str) -> int:
        return dict(self.ranking).get(codigo, 0)


def identificar(texto: str) -> Identificacao:
    t = normalizar(texto)
    achados: dict[str, tuple[int, list[str]]] = {}
    for cod, sinais in _SINAIS_NORM.items():
        soma, quais = 0, []
        for s, peso in sinais:
            if s and f" {s} " in t:
                soma += peso
                quais.append(s)
        if soma:
            achados[cod] = (soma, quais)
    ranking = tuple(sorted(((c, p) for c, (p, _) in achados.items()), key=lambda x: (-x[1], x[0])))
    if not ranking or ranking[0][1] < MINIMO:
        return Identificacao(None, None, ranking[0][1] if ranking else 0, (), ranking)
    cod, pontos = ranking[0]
    segundo = ranking[1][1] if len(ranking) > 1 else 0
    alta = pontos >= ALTA and (pontos - segundo >= 3 or segundo <= pontos * 0.6)
    return Identificacao(cod, "alta" if alta else "media", pontos, tuple(achados[cod][1]), ranking)


def coerente(ident: Identificacao, esperado: str) -> bool:
    """A foto combina com o item do checklist em que o cliente a pôs? (o esperado com sinais suficientes, mesmo que
    outro tipo tenha pontuado um pouco mais — um contrato de locação também é "contrato")."""
    return ident.codigo == esperado or ident.pontos_de(esperado) >= MINIMO


def numeros(texto: str) -> tuple[list[str], list[str]]:
    """(CPFs, CNPJs) VÁLIDOS (dígito verificador) que aparecem no texto, só com os dígitos, sem repetir."""
    cnpjs = list(dict.fromkeys("".join(m.groups()) for m in _CNPJ.finditer(texto or "") if cnpj_valido("".join(m.groups()))))
    cpfs = list(dict.fromkeys("".join(m.groups()) for m in _CPF.finditer(texto or "") if cpf_valido("".join(m.groups()))))
    return cpfs, cnpjs
