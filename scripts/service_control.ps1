[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action,
    [string]$WebServiceName = "WireTechCRM-Web",
    [string]$SchedulerServiceName = "WireTechCRM-Scheduler"
)

$ErrorActionPreference = "Stop"
$services = @($WebServiceName, $SchedulerServiceName)

foreach ($name in $services) {
    if (-not (Get-Service -Name $name -ErrorAction SilentlyContinue)) {
        throw "Служба не найдена: $name"
    }
}

switch ($Action) {
    "start" {
        Start-Service $WebServiceName
        Start-Service $SchedulerServiceName
    }
    "stop" {
        Stop-Service $SchedulerServiceName
        Stop-Service $WebServiceName
    }
    "restart" {
        Stop-Service $SchedulerServiceName
        Stop-Service $WebServiceName
        Start-Service $WebServiceName
        Start-Service $SchedulerServiceName
    }
    "status" {
        Get-Service -Name $services | Select-Object Name, Status, StartType
    }
}
