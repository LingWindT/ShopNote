# SPDX-License-Identifier: AGPL-3.0-only
#Requires -Version 7.2
param([ValidateSet('Backup','Verify','Restore','SelfTest')][string]$Mode = 'Backup')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Add-Type -Path (Join-Path $PSScriptRoot 'SigningBackup.cs') -ReferencedAssemblies 'System.Security.Cryptography','System.Runtime.InteropServices','System.Memory','System.Security.SecureString',(Join-Path $PSHOME 'System.Security.Cryptography.ProtectedData.dll')
Add-Type -AssemblyName PresentationFramework
[xml]$layout = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    Title="小站速记 · 更新签名" WindowStartupLocation="CenterScreen" ResizeMode="NoResize"
    Width="500" SizeToContent="Height" Background="#FFFCF6" Foreground="#3F352D"
    FontFamily="Microsoft YaHei UI" FontSize="14" ShowInTaskbar="True">
  <StackPanel Margin="26,22,26,24">
    <TextBlock Name="Heading" FontWeight="Bold" FontSize="21" />
    <TextBlock Name="Help" Margin="0,8,0,18" TextWrapping="Wrap" Foreground="#64594F" LineHeight="23"/>
    <TextBlock Name="FileTitle" FontWeight="SemiBold"/>
    <DockPanel Margin="0,6,0,16">
      <Button Name="Browse" DockPanel.Dock="Right" Width="86" Margin="8,0,0,0" Padding="6" Content="选择位置"/>
      <TextBox Name="Location" IsReadOnly="True" Background="White" Padding="8,7" VerticalContentAlignment="Center"/>
    </DockPanel>
    <TextBlock Name="PassTitle" FontWeight="SemiBold" Text="备份密码"/>
    <PasswordBox Name="Secret" Margin="0,6,0,0" Padding="8,6" MaxLength="256"/>
    <StackPanel Name="ConfirmPanel" Margin="0,14,0,0">
      <TextBlock FontWeight="SemiBold" Text="再次输入密码"/>
      <PasswordBox Name="Confirm" Margin="0,6,0,0" Padding="8,6" MaxLength="256"/>
    </StackPanel>
    <TextBlock Name="Status" TextWrapping="Wrap" Margin="0,15,0,15" LineHeight="22" Foreground="#9C4B23"/>
    <StackPanel Orientation="Horizontal" HorizontalAlignment="Right">
      <Button Name="Cancel" Content="取消" Width="84" Height="36" BorderThickness="0" Background="#F4EEE5" IsCancel="True"/>
      <Button Name="Go" Margin="12,0,0,0" FontWeight="Bold" Background="#FFCD59" Width="144" Height="36" BorderThickness="0" IsDefault="True"/>
    </StackPanel>
  </StackPanel>
</Window>
'@
$window = [Windows.Markup.XamlReader]::Load([System.Xml.XmlNodeReader]::new($layout))
foreach ($id in 'Heading','Help','FileTitle','Browse','Location','PassTitle','Secret','ConfirmPanel','Confirm','Status','Cancel','Go') {
    Set-Variable -Name "ui$id" -Value $window.FindName($id)
}
if ($Mode -eq 'SelfTest') {
    & (Join-Path $root 'tests/signing-key.ps1')
    exit 0
}
$publicFile = Join-Path $PSScriptRoot 'update-public.xml'
$localFile = Join-Path $root '.release-private/signing.dpapi'
$backup = $Mode -eq 'Backup'
$restore = $Mode -eq 'Restore'
if ($backup) {
    try { [SigningBackup]::VerifyLocal($localFile, $publicFile) }
    catch {
        $null = [Windows.MessageBox]::Show('请在能使用原签名私钥的发布机和 Windows 账户上备份，并核对仓库公钥。', '无法使用本地私钥', 'OK', 'Warning')
        exit 1
    }
    $uiHeading.Text = '备份更新签名私钥'
    $uiHelp.Text = '请选择仓库以外的位置，建议使用移动硬盘或 U 盘。完成后会重新读取备份，用当前公钥验证签名。'
    $uiFileTitle.Text = '加密备份保存位置'
    $uiPassTitle.Text = '设置独立密码（至少 16 个字符）'
    $uiStatus.Text = '密码仅在本机使用。请单独保存密码，遗忘后无法用这份备份恢复。'
    $uiGo.Content = '备份并验证'
} else {
    $uiConfirmPanel.Visibility = 'Collapsed'
    $uiHeading.Text = if ($restore) { '恢复更新签名私钥' } else { '验证私钥备份' }
    $uiHelp.Text = if ($restore) { '验证与仓库公钥匹配后，用当前 Windows 用户身份重新保护私钥。已有私钥不会被覆盖。' } else { '尝试解密备份并验证签名。此操作不会修改当前私钥。' }
    $uiFileTitle.Text = '选择加密备份'
    $uiBrowse.Content = '选择文件'
    $uiGo.Content = if ($restore) { '验证并恢复' } else { '验证备份' }
}
$window.Title = '小站速记 · ' + $uiHeading.Text
$uiBrowse.Add_Click({
    if ($backup) {
        $picker = [Microsoft.Win32.SaveFileDialog]::new()
        $picker.FileName = 'ShopNote-signing-' + (Get-Date -Format 'yyyyMMdd') + '.p8'
        $picker.OverwritePrompt = $false
    } else { $picker = [Microsoft.Win32.OpenFileDialog]::new() }
    $picker.Filter = 'PKCS#8 加密私钥 (*.p8)|*.p8'
    $picker.DefaultExt = '.p8'
    $picker.AddExtension = $true
    if (!$picker.ShowDialog($window)) { return }
    $selected = [IO.Path]::GetFullPath($picker.FileName)
    if ($backup -and ($selected.StartsWith(($root + '\'), [StringComparison]::OrdinalIgnoreCase) -or
        [IO.Path]::GetExtension($selected) -ne '.p8' -or (Test-Path -LiteralPath $selected))) {
        $uiStatus.Text = '请在仓库以外选择一个尚不存在的 .p8 文件。'
        return
    }
    $uiLocation.Text = $selected
    $uiLocation.ToolTip = $selected
    $uiLocation.ScrollToEnd()
    $uiStatus.Text = ''
    $null = $uiSecret.Focus()
})
$uiGo.Add_Click({
    if (!$uiLocation.Text) { $uiStatus.Text = '请先选择备份文件位置。'; return }
    if ($restore -and (Test-Path -LiteralPath $localFile)) {
        $uiStatus.Text = '本地已有私钥。请先单独保管原文件，再在干净的源码目录恢复。'
        return
    }
    $a = $uiSecret.SecurePassword
    $b = $uiConfirm.SecurePassword
    try {
        if ($backup -and $a.Length -lt 16) { $uiStatus.Text = '请设置至少 16 个字符的独立密码。'; return }
        $window.Cursor = [Windows.Input.Cursors]::Wait
        if ($backup) {
            [SigningBackup]::Backup($localFile, $publicFile, $uiLocation.Text, $a, $b)
            $message = '已读回加密备份并验证签名。请将备份与密码分开保管。'
        } else {
            $target = if ($restore) { $localFile } else { '' }
            [SigningBackup]::VerifyOrRestore($uiLocation.Text, $publicFile, $a, $target)
            $message = if ($restore) { '签名验证通过，已恢复为当前 Windows 用户的私钥。' } else { '密码正确，备份可以签名，与当前公钥匹配。' }
        }
        $uiSecret.Clear()
        $uiConfirm.Clear()
        $window.Cursor = $null
        $null = [Windows.MessageBox]::Show($window, $message, '操作成功', 'OK', 'Information')
        $window.DialogResult = $true
    } catch {
        $uiStatus.Text = switch ($_.Exception.GetBaseException()) {
            { $_ -is [ArgumentException] } { '请确认两次输入的密码一致。'; break }
            { $_ -is [IO.InvalidDataException] } { '备份损坏或私钥与当前公钥不匹配，已停止。'; break }
            { $_ -is [Security.Cryptography.CryptographicException] } {
                if ($backup) { '无法解密或验证私钥。请确认当前 Windows 账户和原发布机一致。' }
                else { '请检查密码和备份文件，验证未通过。' }
                break
            }
            default { '操作未完成。请检查文件位置、写入权限及是否存在同名文件。' }
        }
    } finally { $window.Cursor = $null; $a.Dispose(); $b.Dispose() }
})
$window.Add_ContentRendered({ $null = $window.Activate() })
try { $ok = $window.ShowDialog() }
finally { $uiSecret.Clear(); $uiConfirm.Clear() }
if (!$ok) { exit 2 }
