# SPDX-License-Identifier: AGPL-3.0-only
# Called by tools/signing-key.ps1 -Mode SelfTest. Only disposable identities are used.
$ErrorActionPreference = 'Stop'
$workspace = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\.tmp'))
$testDir = Join-Path $workspace ('key-test-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $testDir -Force
function New-TestPassword {
    $value = [Security.SecureString]::new()
    foreach ($c in ([guid]::NewGuid().ToString('N') + '示例').ToCharArray()) { $value.AppendChar($c) }
    $value.MakeReadOnly()
    return $value
}
function Assert-Rejected([scriptblock]$Operation) {
    try { & $Operation } catch { return }
    throw 'Expected failure'
}
$pass = New-TestPassword
$wrong = New-TestPassword
try {
    $key = Join-Path $testDir 'signing.dpapi'
    $pub = Join-Path $testDir 'public.xml'
    $backupFile = Join-Path $testDir 'test.p8'
    $restored = Join-Path $testDir 'restored.dpapi'
    $otherPub = Join-Path $testDir 'other.xml'
    $signer = Join-Path $testDir 'sign.exe'
    $source = Join-Path $PSScriptRoot '..\tools\sign_update.cs'
    & "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /r:System.Security.dll "/out:$signer" $source
    if ($LASTEXITCODE) { throw 'Test compiler failed' }
    & $signer init $key $pub
    if ($LASTEXITCODE) { throw 'Key initialization failed' }
    & $signer init (Join-Path $testDir 'other.dpapi') $otherPub
    if ($LASTEXITCODE) { throw 'Second key initialization failed' }
    [SigningBackup]::VerifyLocal($key, $pub)
    Assert-Rejected { [SigningBackup]::VerifyLocal($key, $otherPub) }
    Assert-Rejected { [SigningBackup]::Backup($key, $pub, $backupFile, $pass, $wrong) }
    if (Test-Path $backupFile) { throw 'Password mismatch created a file' }
    [SigningBackup]::Backup($key, $pub, $backupFile, $pass, $pass)
    Assert-Rejected { [SigningBackup]::Backup($key, $pub, $backupFile, $wrong, $wrong) }
    [SigningBackup]::VerifyOrRestore($backupFile, $pub, $pass, '')
    Assert-Rejected { [SigningBackup]::VerifyOrRestore($backupFile, $pub, $wrong, $restored) }
    Assert-Rejected { [SigningBackup]::VerifyOrRestore($backupFile, $otherPub, $pass, $restored) }
    $damaged = Join-Path $testDir 'damaged.p8'
    [IO.File]::WriteAllBytes($damaged, ([IO.File]::ReadAllBytes($backupFile) + 0))
    Assert-Rejected { [SigningBackup]::VerifyOrRestore($damaged, $pub, $pass, $restored) }
    if (Test-Path $restored) { throw 'Failed checks wrote a key' }
    [SigningBackup]::VerifyOrRestore($backupFile, $pub, $pass, $restored)
    Assert-Rejected { [SigningBackup]::VerifyOrRestore($backupFile, $pub, $pass, $restored) }
    $before = 'test' | & $signer sign $key $pub
    $after = 'test' | & $signer sign $restored $pub
    if (!$before -or $before -cne $after -or $LASTEXITCODE) { throw 'Signature did not match' }
    Write-Output 'Backup, verification, restore, signature equality and refusal cases passed.'
} finally {
    $pass.Dispose()
    $wrong.Dispose()
    $location = (Resolve-Path -LiteralPath $testDir).ProviderPath
    if ($location -eq $testDir -and (Split-Path $location -Parent) -eq $workspace -and
        (Split-Path $location -Leaf) -match '^key-test-[0-9a-f]{32}$' -and
        !((Get-Item -LiteralPath $testDir).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Get-ChildItem -LiteralPath $location -File | Remove-Item -Force
        [IO.Directory]::Delete($location)
    }
}
