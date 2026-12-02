# Abre a demonstração com dados FICTÍCIOS em http://127.0.0.1:8791 (pasta própria; o banco real não é tocado).
# Cada vez que roda, a demonstração é montada de novo e as senhas mudam: veja acesso-demo.txt na pasta que aparece.
# .\demo.ps1 codigo  -> mostra o código do segundo fator de agora (sem precisar do celular).
$py = Join-Path $env:USERPROFILE ".venvs\app-advocacia\Scripts\python.exe"
Set-Location $PSScriptRoot
if ($args.Count -gt 0 -and $args[0] -eq "codigo") {
    & $py -m juridico codigo-demo      # o código do segundo fator de agora (contas da equipe da demonstração)
} else {
    & $py -m juridico demo
}
