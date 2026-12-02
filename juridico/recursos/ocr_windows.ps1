# OCR do proprio Windows (Windows.Media.Ocr) - modulo 2 (coleta).
# Le o arquivo em BASE64 pela entrada padrao (nenhuma copia em claro no disco) e devolve JSON pela saida padrao.
# Imagem (JPEG/PNG; a orientacao EXIF da foto do celular e respeitada) ou PDF (Windows.Data.Pdf, ate -Paginas paginas).
# Chamado por juridico/infra/ocr_windows.py - nao precisa de nada instalado alem do Windows 10/11 com o idioma de OCR.
param(
    [ValidateSet("imagem", "pdf")][string]$Tipo = "imagem",
    [string]$Idioma = "pt-BR",
    [ValidateRange(1, 20)][int]$Paginas = 5,
    [ValidateRange(600, 4000)][int]$Largura = 2000
)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Saida($obj) { [Console]::Out.Write(($obj | ConvertTo-Json -Depth 6 -Compress)) }

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]

    $metodos = [System.WindowsRuntimeSystemExtensions].GetMethods()
    $asTaskOp = $metodos | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
    $asTaskAcao = $metodos | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq "IAsyncAction" } | Select-Object -First 1

    function Esperar($operacao, [Type]$tipo) {
        $t = $asTaskOp.MakeGenericMethod($tipo).Invoke($null, @($operacao))
        $null = $t.Wait(-1)
        $t.Result
    }
    function EsperarAcao($acao) {
        $t = $asTaskAcao.Invoke($null, @($acao))
        $null = $t.Wait(-1)
    }
    function Fluxo([byte[]]$bytes) {
        $ms = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
        $dw = New-Object Windows.Storage.Streams.DataWriter($ms)
        $dw.WriteBytes($bytes)
        $null = Esperar ($dw.StoreAsync()) ([UInt32])
        $null = $dw.DetachStream()
        $ms.Seek(0)
        return , $ms
    }
    function Bitmap($fluxo) {
        $dec = Esperar ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($fluxo)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $maximo = [double][Windows.Media.Ocr.OcrEngine]::MaxImageDimension
        $escala = [Math]::Min(1.0, $maximo / [Math]::Max($dec.PixelWidth, $dec.PixelHeight))
        $tr = New-Object Windows.Graphics.Imaging.BitmapTransform
        if ($escala -lt 1.0) {
            $tr.ScaledWidth = [UInt32][Math]::Floor($dec.PixelWidth * $escala)
            $tr.ScaledHeight = [UInt32][Math]::Floor($dec.PixelHeight * $escala)
        }
        $op = $dec.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
            [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied, $tr,
            [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation,
            [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)
        return , (Esperar $op ([Windows.Graphics.Imaging.SoftwareBitmap]))
    }

    $motor = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language($Idioma)))
    if ($null -eq $motor) { $motor = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
    if ($null -eq $motor) { throw "nenhum idioma de OCR instalado no Windows" }

    function Ler($bmp) {
        $r = Esperar ($motor.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        $linhas = New-Object System.Collections.Generic.List[string]
        foreach ($l in $r.Lines) { $linhas.Add($l.Text) }
        return @{ linhas = $linhas.ToArray() }
    }

    $b64 = [Console]::In.ReadToEnd()
    $bytes = [Convert]::FromBase64String($b64.Trim())
    $lidas = New-Object System.Collections.Generic.List[object]
    $total = 1
    if ($Tipo -eq "pdf") {
        $doc = Esperar ([Windows.Data.Pdf.PdfDocument]::LoadFromStreamAsync((Fluxo $bytes))) ([Windows.Data.Pdf.PdfDocument])
        $total = [int]$doc.PageCount
        for ($i = 0; $i -lt [Math]::Min($total, $Paginas); $i++) {
            $pg = $doc.GetPage([UInt32]$i)
            $saida = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
            $opcoes = New-Object Windows.Data.Pdf.PdfPageRenderOptions
            $opcoes.DestinationWidth = [UInt32]$Largura
            EsperarAcao ($pg.RenderToStreamAsync($saida, $opcoes))
            $saida.Seek(0)
            $lidas.Add((Ler (Bitmap $saida)))
        }
    } else {
        $lidas.Add((Ler (Bitmap (Fluxo $bytes))))
    }
    Saida @{ ok = $true; idioma = $motor.RecognizerLanguage.LanguageTag; total_paginas = $total; paginas = $lidas.ToArray() }
} catch {
    Saida @{ ok = $false; erro = $_.Exception.Message }
}
