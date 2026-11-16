#Requires -Version 7.0
# Fixed-scope observer for the archived Windows host -> Reef VMware topology.
# Run in its own PowerShell process. Stdout is the inventory protocol.
Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

$records = [Collections.Generic.List[object]]::new()
$identityMatch = $false
$observerComplete = $true
$vmDirectory = 'F:\VMs\Reef'
$vmxPath = 'F:\VMs\Reef\Reef.vmx'
$expectedHost = 'PC-20260808MZPC'
$expectedUuid = '56 4d 50 52 1a 02 c2 dc-72 dd d2 74 02 16 e9 5b'

function Add-Observation($Group, $Field, $Status, $Value, $Source, $Note) {
    $records.Add([ordered]@{
        group = $Group
        field = $Field
        status = $Status
        value = $Value
        source = $Source
        note = $Note
    })
    # CIM and version providers may return an individual null even when the query succeeds.
    if ($Status -notin @('configuration readback', 'runtime observation')) { return }
    $index = 0
    foreach ($item in @($Value)) {
        if ($item -is [Collections.IDictionary]) {
            $prefix = if ($Value -is [array]) { "$Field[$index]" } else { $Field }
            foreach ($member in $item.Keys) {
                $v = $item[$member]
                if ($null -eq $v -or ($v -is [string] -and [string]::IsNullOrWhiteSpace($v))) {
                    Add-Observation $Group "$prefix.$member" unknown $null $Source 'The provider returned no value for this field.'
                }
            }
        }
        $index++
    }
}

function Read-BackingDevices($Volume) {
    $source = 'Local Win32_LogicalDiskToPartition association for F:'
    try {
        if ($null -eq $Volume) { throw 'Volume unavailable' }
        $parts = @(Get-CimAssociatedInstance -InputObject $Volume -Association Win32_LogicalDiskToPartition -ResultClassName Win32_DiskPartition -OperationTimeoutSec 4 |
            Select-Object -First 9)
        if ($parts.Count -eq 0 -or $parts.Count -gt 8) { throw 'Unsupported partition mapping' }
        $mapping = @($parts | ForEach-Object {
            [ordered]@{ disk_number = $_.DiskIndex; partition_index = $_.Index
                        offset_bytes = $_.StartingOffset; size_bytes = $_.Size }
        })
        Add-Observation storage backing_partitions 'configuration readback' $mapping $source 'Partition extents reported for this drive letter. Volumes can share an underlying disk.'
    } catch {
        Add-Observation storage backing_partitions unknown $null $source 'Could not establish a mapping of one to eight partitions for this volume.'
        Add-Observation storage backing_disk unknown $null $source 'The disk query requires an associated partition with a disk number.'
        return
    }
    $seen = [Collections.Generic.HashSet[uint32]]::new()
    foreach ($partition in $parts) {
        if ($null -eq $partition.DiskIndex) { continue }
        $number = [uint32]$partition.DiskIndex
        if (-not $seen.Add($number)) { continue }
        $source = "Local MSFT_Disk Number=$number mapped from F:"
        try {
            $disks = @(Get-CimInstance -Namespace 'root/Microsoft/Windows/Storage' -ClassName MSFT_Disk -Filter "Number=$number" -Property Number, BusType, Size -OperationTimeoutSec 4 |
                Select-Object -First 2)
            if ($disks.Count -ne 1 -or $disks[0].Number -ne $number) { throw 'No unique disk' }
            $disk = $disks[0]
            Add-Observation storage "disk_$number" 'configuration readback' ([ordered]@{
                disk_number = $disk.Number; bus_type_code = $disk.BusType; size_bytes = $disk.Size
            }) $source 'Bus type is the MSFT_Disk.BusType numeric enumeration. Size describes the Windows-visible disk, including virtual or pooled devices.'
            if ($null -ne $disk.BusType -and $disk.BusType -eq 0) {
                Add-Observation storage "disk_$number.bus_type" unknown $null $source 'MSFT_Disk returned the Unknown bus type (0).'
            }
        } catch { Add-Observation storage "disk_$number" unknown $null $source 'Disk bus and size could not be read for this partition mapping.' }
    }
}

function Read-ReefFileMetadata($Name, $Field) {
    $path = Join-Path $vmDirectory $Name
    try {
        $item = Get-Item -LiteralPath $path -Force
        if ($item.PSIsContainer -or $item.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected file type' }
        Add-Observation storage $Field 'runtime observation' ([ordered]@{
            present = $true; file_length_bytes = $item.Length; last_write_utc = $item.LastWriteTimeUtc.ToString('o')
        }) $path 'Default Reef-local file only. Metadata does not establish a full chain, recoverability or allocated extents.'
    } catch [System.Management.Automation.ItemNotFoundException] {
        Add-Observation storage $Field 'runtime observation' ([ordered]@{ present = $false }) $path 'Absent at this exact default location when checked. Other locations were outside the readback.'
    } catch { Add-Observation storage $Field unknown $null $path 'Regular file metadata was unavailable or the entry was redirected.' }
}

function Read-HostInventory {
    $actualHost = [Environment]::MachineName
    if ($actualHost -ne $expectedHost) {
        Add-Observation target host_name conflict $actualHost 'Environment.MachineName' 'Host name differs from the bound H27 physical host. Target reads stopped.'
        return
    }
    Add-Observation target host_name 'runtime observation' $actualHost 'Environment.MachineName' 'Host name agrees with the historical preflight.'

    $map = @{}
    $keys = [string[]]@('displayName', 'uuid.bios', 'numvcpus', 'memsize', 'guestOS', 'vhv.enable')
    $diskKeyPattern = '^(scsi|sata|ide|nvme)\d+:\d+\.(fileName|present|deviceType)$'
    try {
        $drive = [IO.DriveInfo]::new('F:\')
        if ($drive.DriveType -ne [IO.DriveType]::Fixed) {
            Add-Observation target vmx_path conflict $null 'F: drive type' 'The bound VMX must be on a local fixed volume. Target reads stopped.'
            return
        }
        # Check every path component before opening the configuration. Do not follow redirects.
        foreach ($component in @('F:\', 'F:\VMs', $vmDirectory, $vmxPath)) {
            $entry = Get-Item -LiteralPath $component -Force
            if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                Add-Observation target vmx_path conflict $null 'VMX path metadata' 'A reparse point interrupts the bound path. Target reads stopped.'
                return
            }
        }
        if ($entry.PSIsContainer -or $entry.FullName -ne $vmxPath -or $entry.Length -gt 1048576) {
            Add-Observation target vmx_path conflict $null 'VMX path metadata' 'The bound VMX is outside the expected regular-file shape. Target reads stopped.'
            return
        }
        $bytes = [IO.File]::ReadAllBytes($vmxPath)
        if ($bytes.Length -gt 1048576) { throw 'VMX exceeds the inventory limit' }
        foreach ($line in ([Text.Encoding]::UTF8.GetString($bytes) -split '\r?\n')) {
            if ($line -match '^\s*([A-Za-z0-9:.]+)\s*=\s*"([^"]*)"\s*$') {
                $key, $setting = $Matches[1], $Matches[2]
                if ($key -in $keys -or $key -match $diskKeyPattern) {
                    if ($map.ContainsKey($key)) {
                        Add-Observation target vmx_binding conflict $null 'Allowlisted VMX keys' 'Duplicate fields prevent an unambiguous binding. Target reads stopped.'
                        return
                    }
                    $map[$key] = $setting
                }
            }
        }
        if (-not $map.ContainsKey('displayName') -or -not $map.ContainsKey('uuid.bios')) {
            Add-Observation target vmx_binding unknown $null 'VMX displayName + uuid.bios' 'A required identifier is unavailable. Target reads stopped.'
            return
        }
        if ($map['displayName'] -cne 'Reef' -or $map['uuid.bios'] -ne $expectedUuid) {
            Add-Observation target vmx_binding conflict $null 'VMX displayName + uuid.bios' 'Identifiers disagree with the H27 branch record. Target reads stopped.'
            return
        }
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $digest = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
        finally { $sha.Dispose() }
    } catch {
        Add-Observation target vmx_binding unknown $null 'Fixed Reef VMX' 'The required local configuration could not be read and verified. Target reads stopped.'
        return
    }

    $script:identityMatch = $true
    Add-Observation target vmx_binding 'configuration readback' ([ordered]@{
        path = $vmxPath; display_name = 'Reef'; bios_uuid = $expectedUuid; sha256 = $digest
    }) 'Fixed Reef VMX, one byte image' 'Bound by host name, local path, display name and BIOS UUID. The digest identifies this observation.'

    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -Property Caption, Version, BuildNumber -OperationTimeoutSec 5
        Add-Observation hosting physical_os 'runtime observation' ([ordered]@{
            name = $os.Caption; version = $os.Version; build = $os.BuildNumber
        }) 'Local Win32_OperatingSystem' 'Operating system currently reporting on the bound host.'
    } catch { Add-Observation hosting physical_os unknown $null 'Local Win32_OperatingSystem' 'OS version and build unavailable.' }
    try {
        $machine = Get-CimInstance -ClassName Win32_ComputerSystem -Property Manufacturer, Model, TotalPhysicalMemory, HypervisorPresent -OperationTimeoutSec 5
        Add-Observation hosting host_hardware 'runtime observation' ([ordered]@{
            manufacturer = $machine.Manufacturer; model = $machine.Model
            visible_physical_memory_bytes = $machine.TotalPhysicalMemory; hypervisor_present = $machine.HypervisorPresent
        }) 'Local Win32_ComputerSystem' 'Win32 host view. Total memory is distinct from headroom available to Reef.'
    } catch { Add-Observation hosting host_hardware unknown $null 'Local Win32_ComputerSystem' 'Host system identity, memory or hypervisor readback unavailable.' }
    try {
        $cpus = @(Get-CimInstance -ClassName Win32_Processor -Property Name, NumberOfCores, NumberOfLogicalProcessors -OperationTimeoutSec 5 |
            ForEach-Object { [ordered]@{ model = $_.Name; cores = $_.NumberOfCores; logical_processors = $_.NumberOfLogicalProcessors } })
        if ($cpus.Count -eq 0) { throw 'No CPU readback' }
        Add-Observation hosting physical_cpu 'runtime observation' $cpus 'Local Win32_Processor' 'One entry per processor instance reported on the host.'
    } catch { Add-Observation hosting physical_cpu unknown $null 'Local Win32_Processor' 'Physical CPU inventory is unavailable.' }

    # Historical installation path. Absence here does not exclude another installation.
    $install = 'C:\Program Files\VMware\VMware Workstation'
    $build = $null
    try {
        $product = (Get-Item -LiteralPath (Join-Path $install 'vmware.exe')).VersionInfo
        Add-Observation hosting workstation_version 'configuration readback' ([ordered]@{
            product = $product.ProductName; product_version = $product.ProductVersion; file_version = $product.FileVersion
            file_build = $product.FileBuildPart; file_private_part = $product.FilePrivatePart
        }) 'Fixed Workstation executable version resource' 'Preserve the version strings as reported. File version parts can differ from a VMware build identifier.'
        foreach ($versionText in @($product.ProductVersion, $product.FileVersion)) {
            if ($versionText -match '\bbuild[\s-]+(\d+)\b') {
                $build = $Matches[1]
                break
            }
        }
    } catch { Add-Observation hosting workstation_version unknown $null 'Fixed Workstation executable' 'Product/build could not be obtained at the historical path.' }
    if ($build) {
        Add-Observation hosting workstation_build 'configuration readback' $build 'Workstation executable version text' 'Read from an explicit build label in the product or file version text.'
    } else { Add-Observation hosting workstation_build unknown $null 'Workstation executable version text' 'No explicit vendor build label was available. File version components are preserved separately.' }

    foreach ($setting in @('numvcpus', 'memsize')) {
        [int64]$number = 0
        if ([int64]::TryParse([string]$map[$setting], [ref]$number) -and $number -gt 0) {
            $unit = if ($setting -eq 'memsize') { 'MiB' } else { 'vCPUs' }
            Add-Observation storage $setting 'configuration readback' $number "Reef VMX $setting ($unit)" 'Configured outer-VM allocation. Runtime use and hard limits require separate observations.'
        } else { Add-Observation storage $setting unknown $null "Reef VMX $setting" 'A positive integer allocation was unavailable.' }
    }
    if ($map['vhv.enable'] -in @('TRUE', 'FALSE')) {
        Add-Observation kernel nested_virtualization 'configuration readback' ($map['vhv.enable'] -ieq 'TRUE') 'Reef VMX vhv.enable' 'The switch describes configuration. Effective acceleration must be observed on Reef.'
    } else { Add-Observation kernel nested_virtualization unknown $null 'Reef VMX vhv.enable' 'No explicit readable Boolean nesting switch.' }
    if ([string]$map['guestOS'] -match '^[a-zA-Z0-9_-]{1,64}$') {
        Add-Observation target guest_os_profile 'configuration readback' $map['guestOS'] 'Reef VMX guestOS' 'Configured VMware profile. Actual guest OS and kernel come from the Reef observer.'
    } else { Add-Observation target guest_os_profile unknown $null 'Reef VMX guestOS' 'Guest OS profile absent or outside recognized syntax.' }

    $diskCount = 0
    foreach ($key in ($map.Keys | Sort-Object)) {
        if ($key -notmatch '^(scsi|sata|ide|nvme)\d+:\d+\.fileName$') { continue }
        $device = $key.Substring(0, $key.LastIndexOf('.'))
        if ($map["$device.present"] -eq 'FALSE' -or $map["$device.deviceType"] -match 'cdrom') { continue }
        $name = $map[$key]
        if ($name -notmatch '\.vmdk$') { continue }
        $diskCount++
        # Restrict reads to a Reef disk or snapshot descriptor directly under the known VM directory.
        if ($name -notmatch '^Reef(?:-\d{6})?\.vmdk$') {
            Add-Observation storage "$device.backing" unknown $null 'Reef VMX disk attachment' 'An attachment is outside the Reef disk filename allowlist. Its path and contents were not collected.'
            continue
        }
        $diskPath = Join-Path $vmDirectory $name
        Add-Observation storage "$device.backing" 'configuration readback' $diskPath "Reef VMX $key" 'Configured VMDK entry. A snapshot leaf may depend on additional files.'
        try {
            $disk = Get-Item -LiteralPath $diskPath -Force
            if ($disk.PSIsContainer -or ($disk.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Unsupported disk entry' }
            Add-Observation storage "$device.file_length_bytes" 'runtime observation' $disk.Length 'Reef VMDK file metadata' 'Logical length of this file only. A descriptor or sparse VMDK length is insufficient to calculate physical allocation.'
        } catch { Add-Observation storage "$device.file_length_bytes" unknown $null 'Reef VMDK file metadata' 'A regular file under the bound directory could not be verified.' }
    }
    if ($diskCount -eq 0) { Add-Observation storage disk_attachment unknown $null 'Reef VMX disk attachment' 'No VMDK attachment was identified from the allowed controller fields.' }
    $volume = $null
    try {
        $volume = Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DeviceID='F:'" -Property DeviceID, DriveType, FileSystem, Size, FreeSpace -OperationTimeoutSec 5
        if ($null -eq $volume -or $volume.DeviceID -ne 'F:') { throw 'Unavailable volume' }
        Add-Observation storage backing_volume 'runtime observation' ([ordered]@{
            volume = $volume.DeviceID; drive_type = $volume.DriveType; filesystem = $volume.FileSystem
            logical_capacity_bytes = $volume.Size; logical_free_bytes = $volume.FreeSpace
        }) 'Local Win32_LogicalDisk for F: only' 'Shared host volume capacity and free bytes at observation time. Neither is an exclusive Reef reservation.'
    } catch { Add-Observation storage backing_volume unknown $null 'Local Win32_LogicalDisk for F:' 'Capacity, free space or filesystem unavailable.' }
    Read-BackingDevices $volume
    Read-ReefFileMetadata 'Reef.vmsd' snapshot_catalog_file
    Read-ReefFileMetadata 'vmware.log' default_vm_log
    Add-Observation storage backing_allocation unknown $null 'VMDK file metadata and F: volume figures' 'These interfaces supply logical byte lengths. Allocated extents and sparse growth remain unmeasured.'
    Add-Observation storage snapshot_chain unknown $null 'VMX disk fields and default Reef.vmsd metadata' 'No descriptor or catalog contents were read. Parent dependencies, complete snapshot inventory and total allocated bytes remain unverified.'
    Add-Observation storage temporary_and_rotated_logs unknown $null 'Fixed vmware.log metadata scope' 'Temporary files, rotating logs and custom log locations were outside the targeted metadata checks.'
    Add-Observation storage quota_and_headroom unknown $null 'Win32_LogicalDisk capacity and free-space sample' 'The sample establishes neither a Reef quota nor reserved closeout headroom.'

    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        try {
            $principal = [Security.Principal.WindowsPrincipal]::new($identity)
            Add-Observation control current_operator 'runtime observation' ([ordered]@{
                name = $identity.Name; sid = $identity.User.Value
                local_admin_enabled = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
            }) 'WindowsIdentity and effective WindowsPrincipal' 'Scope is the observer process token on the host. Guest and child-controller privileges have separate scopes.'
        } finally { $identity.Dispose() }
    } catch { Add-Observation control current_operator unknown $null 'Observer Windows access token' 'Effective observer identity could not be read.' }
    try {
        $privileges = @(& 'C:\Windows\System32\whoami.exe' /priv /fo csv /nh 2>$null |
            ConvertFrom-Csv -Header Name, Description, State | Where-Object { $_.Name -cmatch '^Se[A-Za-z]+Privilege$' } |
            ForEach-Object { [ordered]@{ name = $_.Name; state = $_.State } })
        if ($LASTEXITCODE -ne 0 -or $privileges.Count -eq 0) { throw 'Token privilege query failed' }
        Add-Observation control token_privileges 'runtime observation' $privileges 'Fixed whoami /priv for the observer token' 'Privilege states retain the OS display language. No VM authorization is inferred.'
    } catch { Add-Observation control token_privileges unknown $null 'Observer Windows access token' 'Privilege names and states could not be read.' }

    $vmrunPath = Join-Path $install 'vmrun.exe'
    try {
        $tool = Get-Item -LiteralPath $vmrunPath
        Add-Observation control vmrun_file 'configuration readback' ([ordered]@{
            path = $tool.FullName; version = $tool.VersionInfo.FileVersion
        }) 'Fixed vmrun executable metadata' 'Presence of the host tool only. This observer does not invoke it.'
    } catch { Add-Observation control vmrun_file unknown $null 'Fixed vmrun executable path' 'Tool metadata unavailable at the historical location.' }
    Add-Observation control child_stop_authority unknown $null 'Host observer coverage' 'Ability to stop only the designated inner Habitat from outside that Habitat requires a separate G2-b/G2-c exercise.'
}

try { Read-HostInventory }
catch {
    $observerComplete = $false
    Add-Observation control host_observer unknown $null 'Host readback' 'An unexpected local read failure left the inventory incomplete.'
}
$result = [ordered]@{ identity_match = $identityMatch; observer_complete = $observerComplete; observations = $records.ToArray() }
[Console]::Out.WriteLine((ConvertTo-Json -InputObject $result -Depth 7 -Compress))
