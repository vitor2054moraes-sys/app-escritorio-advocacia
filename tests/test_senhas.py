"""Política de senha: a lista das senhas mais vazadas (ASVS 5.0, 6.2.4)."""
from juridico.infra import senhas


def test_recusa_as_senhas_mais_vazadas_que_cabem_na_politica():
    lista = senhas.vazadas()
    assert len(lista) >= 3000                                            # o ASVS pede pelo menos 3000
    assert all(senhas.MIN_SENHA <= len(x) <= senhas.MAX_SENHA for x in lista)
    assert not any("@" in x for x in lista)                              # nada que pareça e-mail no git
    for ruim in ("q1w2e3r4t5y6", "1QAZ2WSX3EDC", "qwerty123456"):
        assert "comum" in " ".join(senhas.problemas(ruim))
    assert senhas.problemas("girassol azul no telhado da praca") == []
