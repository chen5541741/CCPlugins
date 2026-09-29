param([ValidateSet('codex', 'claude')][string]$Platform = 'codex')
# UTF-8/argv bridge to Git Bash, plus a fast cancellation marker for Interrupt.
$ErrorActionPreference = 'Stop'
try {
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [Console]::InputEncoding = $utf8
    [Console]::OutputEncoding = $utf8
    $payload = [Console]::In.ReadToEnd()
    $hookEvent = ConvertFrom-Json -InputObject $payload
    # Codex limits Interrupt hooks to 3s. A native cancellation marker avoids
    # starting Git Bash on this latency-sensitive path. Bash uses the same key.
    if ($hookEvent.hook_event_name -eq 'Interrupt' -and $Platform -eq 'codex') {
        if ($hookEvent.session_id -and $hookEvent.turn_id) {
            $identity = $Platform + "`n" + $hookEvent.session_id + "`n" + $hookEvent.turn_id
            $sha = [System.Security.Cryptography.SHA256]::Create()
            $key = ([BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($identity)))).Replace('-', '').ToLowerInvariant()
            $sha.Dispose()
            $userRoot = if ($env:HOME) { $env:HOME } else { $env:USERPROFILE }
            $stateRoot = if ($env:KOOK_STATE_DIR) { $env:KOOK_STATE_DIR } else { $userRoot + '/.cache/kook-notify/state' }
            if ($stateRoot -match '^/([A-Za-z])/(.*)$') { $stateRoot = $Matches[1] + ':/' + $Matches[2] }
            [void][System.IO.Directory]::CreateDirectory($stateRoot)
            [System.IO.File]::WriteAllText((Join-Path $stateRoot ($key + '.cancel')), '', $utf8)
        }
        exit 0
    }
    $candidates = @()
    if ($env:KOOK_GIT_BASH) { $candidates += $env:KOOK_GIT_BASH }
    $gitCommand = Get-Command git.exe -ErrorAction SilentlyContinue
    if ($gitCommand) {
        $gitRoot = Split-Path (Split-Path $gitCommand.Source -Parent) -Parent
        $candidates += Join-Path $gitRoot 'bin\bash.exe'
    }
    foreach ($registryKey in @('HKCU:\Software\GitForWindows', 'HKLM:\Software\GitForWindows')) {
        $install = Get-ItemProperty -LiteralPath $registryKey -ErrorAction SilentlyContinue
        if ($install.InstallPath) { $candidates += Join-Path $install.InstallPath 'bin\bash.exe' }
    }
    if ($env:ProgramFiles) { $candidates += Join-Path $env:ProgramFiles 'Git\bin\bash.exe' }
    if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA 'Programs\Git\bin\bash.exe' }
    $bashExe = $null
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $bashExe = $candidate; break }
    }
    if (-not $bashExe) { throw 'Git Bash not found. Install Git for Windows or set KOOK_GIT_BASH.' }
    $scriptFile = (Join-Path $PSScriptRoot 'on-event.sh').Replace('\', '/')
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $bashExe
    $startInfo.EnvironmentVariables['LC_ALL'] = 'C.UTF-8'
    $startInfo.Arguments = '--noprofile --norc "' + $scriptFile + '" ' + $Platform
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.StandardOutputEncoding = $utf8
    $startInfo.StandardErrorEncoding = $utf8
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    [void]$process.Start()
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    $payloadBytes = $utf8.GetBytes($payload)
    $process.StandardInput.BaseStream.Write($payloadBytes, 0, $payloadBytes.Length)
    $process.StandardInput.Close()
    if (-not $process.WaitForExit(15000)) {
        $process.Kill()
        throw 'Notification hook timed out; task continues.'
    }
    $diagnostic = $stderr.GetAwaiter().GetResult()
    if ($diagnostic) { [Console]::Error.Write($diagnostic) }
    $process.Dispose()
} catch {
    [Console]::Error.WriteLine('kook-notify: ' + $_.Exception.Message)
}
exit 0
