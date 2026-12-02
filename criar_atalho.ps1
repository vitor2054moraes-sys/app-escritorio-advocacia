# App de Advocacia - atalho neste computador (Área de Trabalho e Menu Iniciar).
#
# O atalho abre o site SEM janela de terminal (pythonw) e o navegador em http://127.0.0.1:8790.
# Clicar de novo com o site aberto só reabre o navegador. Para fechar o site: Gerenciador de Tarefas -> pythonw.
# Log do servidor: %LOCALAPPDATA%\AppAdvocacia\logs (servidor.log e app.log). Nada disso vai para o git.
# É o site de VERDADE (banco em %LOCALAPPDATA%\AppAdvocacia). A demonstração com dados fictícios continua
# no .\demo.ps1 (porta 8791).
#
# Uso:     powershell -ExecutionPolicy Bypass -File .\criar_atalho.ps1
# Remover: powershell -ExecutionPolicy Bypass -File .\criar_atalho.ps1 -Remover

param([switch]$Remover)

$nome = "Jur$([char]0x00ED)dico multi$([char]0x00E1)rea.lnk"   # acentos sem depender da codificação do arquivo
$pyw = Join-Path $env:USERPROFILE ".venvs\app-advocacia\Scripts\pythonw.exe"
$icone = Join-Path $PSScriptRoot "juridico\recursos\juridico.ico"   # gerado por tools\gerar_icone.py
$pastas = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))

if (-not $Remover -and -not (Test-Path $pyw)) {
    Write-Host "Ambiente virtual não encontrado em $pyw."
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
foreach ($pasta in $pastas) {
    $lnk = Join-Path $pasta $nome
    if ($Remover) {
        if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk; Write-Host "Removido: $lnk" }
        continue
    }
    $a = $shell.CreateShortcut($lnk)
    $a.TargetPath = $pyw
    $a.Arguments = "-m juridico app"
    $a.WorkingDirectory = $PSScriptRoot
    $a.Description = "App de Advocacia (http://127.0.0.1:8790)"
    if (Test-Path $icone) { $a.IconLocation = "$icone,0" }
    $a.Save()
    Write-Host "Atalho criado: $lnk"
}
