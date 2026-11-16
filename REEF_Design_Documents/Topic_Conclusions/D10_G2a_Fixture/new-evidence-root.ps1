# Create a private evidence directory on the Windows observer only.
# The path is generated here. No caller-supplied output path is accepted.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$operator = [Security.Principal.WindowsIdentity]::GetCurrent().User
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$base = [Environment]::GetFolderPath('LocalApplicationData')
$parent = Get-Item -LiteralPath $base
if (-not $parent.PSIsContainer -or $parent.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
    throw 'Invalid local evidence parent'
}
$leaf = 'REEF-G2a-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N')
$path = Join-Path $parent.FullName $leaf
if (Test-Path -LiteralPath $path) { throw 'Evidence path already exists' }

$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetOwner($operator)
$acl.SetAccessRuleProtection($true, $false)
$inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
foreach ($sid in @($operator, $system)) {
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl, $inherit,
        [Security.AccessControl.PropagationFlags]::None, [Security.AccessControl.AccessControlType]::Allow))
}
[IO.FileSystemAclExtensions]::Create([IO.DirectoryInfo]::new($path), $acl)
$actual = Get-Acl -LiteralPath $path
$rules = @($actual.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
$principals = @($rules | ForEach-Object { $_.IdentityReference.Value } | Sort-Object)
if (-not $actual.AreAccessRulesProtected -or $actual.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $operator.Value -or
    $rules.Count -ne 2 -or @(Compare-Object $principals (@($operator.Value, $system.Value) | Sort-Object)).Count) {
    throw 'Evidence DACL or owner did not match'
}
foreach ($ace in $rules) {
    if ($ace.IsInherited -or $ace.AccessControlType -ne 'Allow' -or $ace.FileSystemRights -ne 'FullControl' -or
        $ace.InheritanceFlags -ne $inherit -or $ace.PropagationFlags -ne 'None') { throw 'Unexpected evidence ACE' }
}
[ordered]@{path=$path; owner=$operator.Value; sddl=$actual.Sddl} | ConvertTo-Json -Depth 2 -Compress
