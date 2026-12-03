# Показывает, какие процессы WebApp/бота находятся в Job-объекте (могут умереть вместе с родителем)
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class J {
  [DllImport("kernel32.dll")] public static extern IntPtr OpenProcess(int a, bool i, int p);
  [DllImport("kernel32.dll")] public static extern bool IsProcessInJob(IntPtr p, IntPtr j, out bool r);
  [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
}
"@
$targets = Get-CimInstance Win32_Process | Where-Object {
  ($_.Name -eq 'python.exe' -and ($_.CommandLine -like '*claude-web*' -or $_.CommandLine -like '*claude_tg*' -or $_.CommandLine -like '*-m app*')) -or $_.Name -eq 'cloudflared.exe'
}
foreach ($t in $targets) {
  $h = [J]::OpenProcess(0x1000, $false, $t.ProcessId); $in = $false
  [void][J]::IsProcessInJob($h, [IntPtr]::Zero, [ref]$in); [void][J]::CloseHandle($h)
  $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($t.ParentProcessId)" -ErrorAction SilentlyContinue
  "{0,-6} {1,-16} job={2,-5} parent={3} ({4})  {5}" -f $t.ProcessId, $t.Name, $in, $t.ParentProcessId, $parent.Name, ($t.CommandLine -replace '\s+', ' ').Substring(0, [Math]::Min(70, $t.CommandLine.Length))
}
