# Mia.bridge v2.0.0 — Application Windows autonome (.NET WinForms, zéro Python, zéro terminal)
# Double-cliquez sur MiaBridge.cmd pour lancer l'interface graphique.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$AppVersion = "2.1.0"
$ConfigDir = Join-Path $env:APPDATA "MiaBridge"
$ConfigFile = Join-Path $ConfigDir "config.json"
$DefaultRoot = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "Mia-Bridge"
$StartupLink = Join-Path ([Environment]::GetFolderPath("Startup")) "MiaBridge.lnk"
$LanCandidates = @("http://mia.local:3000", "http://localhost:3000", "http://127.0.0.1:3000")

function Get-Sha256Hex([byte[]]$Bytes) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Bytes)) -replace '-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Get-HmacHex([string]$Secret, [string]$Ts, [string]$Method, [string]$Path, [byte[]]$BodyBytes) {
    $bodyHash = Get-Sha256Hex $BodyBytes
    $msg = "$Ts`n$($Method.ToUpperInvariant())`n$Path`n$bodyHash"
    $hmac = New-Object System.Security.Cryptography.HMACSHA256 (,[System.Text.Encoding]::UTF8.GetBytes($Secret))
    try { return ([BitConverter]::ToString($hmac.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($msg))) -replace '-', '').ToLowerInvariant() }
    finally { $hmac.Dispose() }
}

function Invoke-SignedApi($Cfg, [string]$Method, [string]$Path, [string]$JsonBody = "") {
    $url = $Cfg.serverURL.TrimEnd('/') + $Path
    $bodyBytes = if ($JsonBody) { [System.Text.Encoding]::UTF8.GetBytes($JsonBody) } else { [byte[]]@() }
    $ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
    $tsStr = $ts.ToString("F3", [System.Globalization.CultureInfo]::InvariantCulture)
    $sig = Get-HmacHex $Cfg.secret $tsStr $Method $Path $bodyBytes
    $headers = @{
        "X-Mia" = "1"
        "Authorization" = "Bearer $($Cfg.token)"
        "X-Mia-Bridge-Ts" = $tsStr
        "X-Mia-Bridge-Sig" = $sig
    }
    $params = @{ Uri = $url; Method = $Method; Headers = $headers; TimeoutSec = 15; UseBasicParsing = $true }
    if ($JsonBody) { $params.Body = $bodyBytes; $params.ContentType = "application/json; charset=utf-8" }
    return Invoke-RestMethod @params
}

function Test-MiaServer([string]$BaseUrl) {
    try {
        $r = Invoke-RestMethod -Uri ($BaseUrl.TrimEnd('/') + "/api/agent/bridge/discover") -TimeoutSec 2 -UseBasicParsing
        return ($r.app -eq "mia")
    } catch { return $false }
}

function Resolve-SafePath([string]$RootDir, [string]$RelPath) {
    $fullRoot = [System.IO.Path]::GetFullPath($RootDir).TrimEnd('\') + '\'
    $candidate = [System.IO.Path]::GetFullPath((Join-Path $RootDir ($RelPath.TrimStart('/', '\'))))
    if (-not $candidate.StartsWith($fullRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Accès refusé hors du dossier autorisé."
    }
    return $candidate
}

function Invoke-BridgeJob([string]$Action, $Payload, [string]$RootDir) {
    if (-not (Test-Path $RootDir)) { New-Item -ItemType Directory -Path $RootDir -Force | Out-Null }
    switch ($Action) {
        "ping" {
            return @{ ok = $true; pong = $true; device = $env:COMPUTERNAME; os = "Windows"; version = $AppVersion }
        }
        "list_files" {
            $fullRoot = [System.IO.Path]::GetFullPath($RootDir).TrimEnd('\') + '\'
            $files = Get-ChildItem -Path $RootDir -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 500 | ForEach-Object {
                $_.FullName.Substring($fullRoot.Length).Replace('\', '/')
            }
            return @{ files = @($files) }
        }
        "read_file" {
            $p = Resolve-SafePath $RootDir $Payload.path
            $content = Get-Content -Path $p -Raw -Encoding UTF8
            return @{ path = $Payload.path; content = $content.Substring(0, [Math]::Min($content.Length, 40000)) }
        }
        "write_file" {
            $p = Resolve-SafePath $RootDir $Payload.path
            $dir = Split-Path -Parent $p
            if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllText($p, [string]$Payload.content, [System.Text.Encoding]::UTF8)
            return @{ saved = $Payload.path }
        }
        "delete_file" {
            $p = Resolve-SafePath $RootDir $Payload.path
            Remove-Item -Path $p -Force
            return @{ deleted = $Payload.path; executed_on = "bridge" }
        }
        "create_dir" {
            $p = Resolve-SafePath $RootDir $Payload.path
            New-Item -ItemType Directory -Path $p -Force | Out-Null
            return @{ created = $Payload.path; executed_on = "bridge" }
        }
        default {
            return @{ ok = $false; unsupported = $true; executed_on = "bridge"; error = "Action '$Action' non prise en charge sur Windows (supportée uniquement sur macOS / PS5)." }
        }
    }
}

# --- GUI ---
$form = New-Object System.Windows.Forms.Form
$form.Text = "Mia.bridge v$AppVersion"
$form.Size = New-Object System.Drawing.Size(480, 520)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false

$lblStatus = New-Object System.Windows.Forms.Label
$lblStatus.Location = New-Object System.Drawing.Point(16, 16)
$lblStatus.Size = New-Object System.Drawing.Size(435, 24)
$lblStatus.Font = New-Object System.Drawing.Font("Segoe UI", 11, [System.Drawing.FontStyle]::Bold)
$lblStatus.Text = "Recherche de Mia sur le réseau local..."
$form.Controls.Add($lblStatus)

$lblServer = New-Object System.Windows.Forms.Label
$lblServer.Location = New-Object System.Drawing.Point(16, 54)
$lblServer.Size = New-Object System.Drawing.Size(95, 22)
$lblServer.Text = "Serveur Mia :"
$form.Controls.Add($lblServer)

$txtServer = New-Object System.Windows.Forms.TextBox
$txtServer.Location = New-Object System.Drawing.Point(115, 52)
$txtServer.Size = New-Object System.Drawing.Size(250, 24)
$txtServer.Text = "http://mia.local:3000"
$form.Controls.Add($txtServer)

$btnDetect = New-Object System.Windows.Forms.Button
$btnDetect.Location = New-Object System.Drawing.Point(372, 51)
$btnDetect.Size = New-Object System.Drawing.Size(80, 26)
$btnDetect.Text = "Détecter"
$form.Controls.Add($btnDetect)

$lblCode = New-Object System.Windows.Forms.Label
$lblCode.Location = New-Object System.Drawing.Point(16, 88)
$lblCode.Size = New-Object System.Drawing.Size(95, 22)
$lblCode.Text = "Code (6 car.) :"
$form.Controls.Add($lblCode)

$txtCode = New-Object System.Windows.Forms.TextBox
$txtCode.Location = New-Object System.Drawing.Point(115, 86)
$txtCode.Size = New-Object System.Drawing.Size(145, 24)
$form.Controls.Add($txtCode)

$btnPair = New-Object System.Windows.Forms.Button
$btnPair.Location = New-Object System.Drawing.Point(268, 85)
$btnPair.Size = New-Object System.Drawing.Size(96, 26)
$btnPair.Text = "Appairer"
$form.Controls.Add($btnPair)

$btnUnpair = New-Object System.Windows.Forms.Button
$btnUnpair.Location = New-Object System.Drawing.Point(372, 85)
$btnUnpair.Size = New-Object System.Drawing.Size(80, 26)
$btnUnpair.Text = "Délier"
$form.Controls.Add($btnUnpair)

$lblFolder = New-Object System.Windows.Forms.Label
$lblFolder.Location = New-Object System.Drawing.Point(16, 126)
$lblFolder.Size = New-Object System.Drawing.Size(348, 22)
$lblFolder.Text = "Dossier : $DefaultRoot"
$form.Controls.Add($lblFolder)

$btnFolder = New-Object System.Windows.Forms.Button
$btnFolder.Location = New-Object System.Drawing.Point(372, 122)
$btnFolder.Size = New-Object System.Drawing.Size(80, 26)
$btnFolder.Text = "Choisir..."
$form.Controls.Add($btnFolder)

$chkAuto = New-Object System.Windows.Forms.CheckBox
$chkAuto.Location = New-Object System.Drawing.Point(16, 160)
$chkAuto.Size = New-Object System.Drawing.Size(435, 24)
$chkAuto.Text = "Démarrer automatiquement avec Windows"
$chkAuto.Checked = (Test-Path $StartupLink)
$form.Controls.Add($chkAuto)

$btnDiag = New-Object System.Windows.Forms.Button
$btnDiag.Location = New-Object System.Drawing.Point(16, 194)
$btnDiag.Size = New-Object System.Drawing.Size(130, 28)
$btnDiag.Text = "Diagnostic"
$form.Controls.Add($btnDiag)

$btnUninstall = New-Object System.Windows.Forms.Button
$btnUninstall.Location = New-Object System.Drawing.Point(280, 194)
$btnUninstall.Size = New-Object System.Drawing.Size(172, 28)
$btnUninstall.Text = "Désinstaller proprement"
$form.Controls.Add($btnUninstall)

$txtLog = New-Object System.Windows.Forms.TextBox
$txtLog.Location = New-Object System.Drawing.Point(16, 236)
$txtLog.Size = New-Object System.Drawing.Size(436, 230)
$txtLog.Multiline = $true
$txtLog.ReadOnly = $true
$txtLog.ScrollBars = "Vertical"
$txtLog.Font = New-Object System.Drawing.Font("Consolas", 9)
$form.Controls.Add($txtLog)

$script:Cfg = $null
$script:RootDir = $DefaultRoot
$script:HelloSent = $false

function Add-Log([string]$Msg) { $txtLog.AppendText("$Msg`r`n") }

if (Test-Path $ConfigFile) {
    try {
        $script:Cfg = Get-Content -Path $ConfigFile -Raw | ConvertFrom-Json
        $txtServer.Text = $script:Cfg.serverURL
        $script:RootDir = $script:Cfg.rootDir
        $lblFolder.Text = "Dossier : $($script:RootDir)"
        $lblStatus.Text = "Connecté ($($script:Cfg.userName))"
    } catch {}
} else {
    foreach ($c in $LanCandidates) {
        if (Test-MiaServer $c) { $txtServer.Text = $c; $lblStatus.Text = "Serveur Mia détecté ($c)"; Add-Log "Serveur détecté : $c"; break }
    }
}

$btnDetect.Add_Click({
    foreach ($c in $LanCandidates) {
        if (Test-MiaServer $c) { $txtServer.Text = $c; Add-Log "Serveur Mia détecté : $c"; return }
    }
    Add-Log "Aucun serveur Mia détecté automatiquement sur le réseau local."
})

$btnFolder.Add_Click({
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    if ($dlg.ShowDialog() -eq "OK") {
        $script:RootDir = $dlg.SelectedPath
        $lblFolder.Text = "Dossier : $($script:RootDir)"
        if ($script:Cfg) {
            $script:Cfg.rootDir = $script:RootDir
            $script:Cfg | ConvertTo-Json | Set-Content -Path $ConfigFile -Encoding UTF8
        }
    }
})

$btnPair.Add_Click({
    $srv = $txtServer.Text.Trim().TrimEnd('/')
    $code = $txtCode.Text.Trim()
    if (-not $srv -or -not $code) { Add-Log "Indique le serveur et le code à 6 caractères."; return }
    try {
        $body = @{
            code = $code
            device_name = $env:COMPUTERNAME
            os_name = "Windows $([System.Environment]::OSVersion.Version)"
            root_label = (Split-Path -Leaf $script:RootDir)
            capabilities = @("files", "ping", "windows-winforms")
        } | ConvertTo-Json
        $res = Invoke-RestMethod -Uri "$srv/api/agent/bridge/pair/exchange" -Method POST -Headers @{"X-Mia"="1"} -ContentType "application/json" -Body $body -UseBasicParsing
        if (-not (Test-Path $ConfigDir)) { New-Item -ItemType Directory -Path $ConfigDir -Force | Out-Null }
        $script:Cfg = [PSCustomObject]@{ serverURL = $srv; token = $res.token; secret = $res.secret; rootDir = $script:RootDir; userName = $res.user_name }
        $script:Cfg | ConvertTo-Json | Set-Content -Path $ConfigFile -Encoding UTF8
        $script:HelloSent = $false
        $txtCode.Text = ""
        $lblStatus.Text = "Connecté ($($res.user_name))"
        Add-Log "Appairé avec succès !"
    } catch {
        Add-Log "Échec appairage : $($_.Exception.Message)"
    }
})

$btnUnpair.Add_Click({
    $script:Cfg = $null
    if (Test-Path $ConfigFile) { Remove-Item $ConfigFile -Force }
    $lblStatus.Text = "Non appairé"
    Add-Log "Appairage supprimé."
})

$chkAuto.Add_CheckedChanged({
    if ($chkAuto.Checked) {
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut($StartupLink)
        $sc.TargetPath = (Join-Path $PSScriptRoot "MiaBridge.cmd")
        $sc.WorkingDirectory = $PSScriptRoot
        $sc.Save()
    } elseif (Test-Path $StartupLink) {
        Remove-Item $StartupLink -Force
    }
})

$btnDiag.Add_Click({
    $ok = Test-MiaServer $txtServer.Text.Trim()
    Add-Log ("Serveur Mia : " + ($(if ($ok) { "OK" } else { "INJOIGNABLE" })))
    Add-Log ("Dossier local : " + ($(if (Test-Path $script:RootDir) { "OK" } else { "Sera créé automatiquement" })))
})

$btnUninstall.Add_Click({
    if ([System.Windows.Forms.MessageBox]::Show("Supprimer la configuration Mia.bridge ?", "Désinstallation", "YesNo") -eq "Yes") {
        if (Test-Path $StartupLink) { Remove-Item $StartupLink -Force }
        if (Test-Path $ConfigDir) { Remove-Item $ConfigDir -Recurse -Force }
        $form.Close()
    }
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 2000
$timer.Add_Tick({
    if (-not $script:Cfg) { return }
    try {
        if (-not $script:HelloSent) {
            $hello = @{
                device_name = $env:COMPUTERNAME
                os_name = "Windows $([System.Environment]::OSVersion.Version)"
                root_label = (Split-Path -Leaf $script:Cfg.rootDir)
                capabilities = @("files", "ping", "windows-winforms")
            } | ConvertTo-Json
            Invoke-SignedApi $script:Cfg "POST" "/api/agent/bridge/worker/hello" $hello | Out-Null
            $script:HelloSent = $true
            $lblStatus.Text = "Connecté ($($script:Cfg.userName))"
        }
        $job = Invoke-SignedApi $script:Cfg "POST" "/api/agent/bridge/worker/next"
        if ($job -and $job.id) {
            try {
                $res = Invoke-BridgeJob $job.action $job.payload $script:Cfg.rootDir
                Invoke-SignedApi $script:Cfg "POST" "/api/agent/bridge/worker/$($job.id)/result" ($res | ConvertTo-Json -Depth 6) | Out-Null
            } catch {
                $err = @{ error = $_.Exception.Message } | ConvertTo-Json
                Invoke-SignedApi $script:Cfg "POST" "/api/agent/bridge/worker/$($job.id)/failure" $err | Out-Null
            }
        }
    } catch {
        $script:HelloSent = $false
        $lblStatus.Text = "Reconnexion automatique..."
    }
})
$timer.Start()

[void]$form.ShowDialog()
