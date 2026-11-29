# Registers the native messaging host with Chrome and Edge for the current user (no admin needed).
# Run again after moving the project folder.   Remove with:  .\install.ps1 -Uninstall
param([switch]$Uninstall)

$name = "com.happyenglish.host"
$manifest = Join-Path $PSScriptRoot "$name.json"
foreach ($browser in "Google\Chrome", "Microsoft\Edge") {
    $key = "HKCU:\Software\$browser\NativeMessagingHosts\$name"
    if ($Uninstall) {
        if (Test-Path $key) { Remove-Item $key; "removed  $key" }
    } else {
        New-Item $key -Force | Out-Null
        Set-ItemProperty $key -Name "(default)" -Value $manifest
        "registered  $key"
    }
}
