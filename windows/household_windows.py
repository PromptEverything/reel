"""Windows registration and narrow OS operations for Reel Household.
Network tasks read only constrained approval data and never execute a staged release.
"""
import argparse
import contextlib
import ctypes
import urllib.request
from datetime import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time

ROOT=Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Reel Household'
SYSTEM=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'
KINDS={'lg':'Reel-TV-LG-8098','roku':'Reel-TV-Roku-8098','googletv':'Reel-TV-GoogleTV-8098'}
CREATE_NO_WINDOW=0x08000000 if os.name=='nt' else 0
BOOT_TASK = 'Reel TV Companion'
SIGN_IN_TASK = 'Reel TV Companion (Signed In)'


def ps(script,**args):
    # Only constant cmdlet expressions are used. All values are process environment data.
    out=subprocess.run([str(SYSTEM/'WindowsPowerShell/v1.0/powershell.exe'),'-NoProfile','-NonInteractive','-Command',
            "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "+script],
            env={**os.environ,**{'REEL_ARG_'+k:str(v) for k,v in args.items()}},capture_output=True,timeout=65,creationflags=CREATE_NO_WINDOW)
    if out.returncode:raise RuntimeError(out.stderr.decode('utf8','replace')[:450])
    return out.stdout.decode('utf-8-sig').strip()


def read(path,default):
    try:
        if path.stat().st_size>256*1024:return default
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return default


def save(path,obj):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj),encoding='utf8')
    os.replace(tmp,path)


def local_ip(value,network,own):
    try:
        obj=ipaddress.IPv4Address(value)
        return str(obj)==value and obj in network and obj not in (network.network_address,network.broadcast_address,ipaddress.ip_address(own))
    except (ValueError,TypeError):return False


def canonical_mac(value):
    mac=re.sub('[:-]','',str(value)).lower()
    return mac if re.fullmatch('[0-9a-f]{12}',mac) and int(mac[:2],16)%2==0 and mac!='000000000000' else ''


def discover(home):
    # Multicast discovery elicits neighbor entries without scanning arbitrary hosts or ports.
    messages=[('239.255.255.250',1900,b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n'),
              ('224.0.0.251',5353,b'\0\0\0\0\0\1\0\0\0\0\0\0\x0b_googlecast\x04_tcp\x05local\0\0\x0c\x80\x01')]
    for address,port,packet in messages:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.bind((home,0));sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(home))
            sock.settimeout(.2);sock.sendto(packet,(address,port))
            end=time.monotonic()+1.3
            while time.monotonic()<end:
                with contextlib.suppress(socket.timeout):sock.recvfrom(4096)


def physical_network():
    raw=ps("""$list=@(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' -and $_.NetAdapter.HardwareInterface } |
        ForEach-Object { $cfg=$_; foreach($a in $_.IPv4Address){[pscustomobject]@{ip=$a.IPAddress;bits=$a.PrefixLength;index=$cfg.InterfaceIndex;alias=$cfg.InterfaceAlias;guid=[string]$cfg.NetAdapter.InterfaceGuid;gateway=[string]@($cfg.IPv4DefaultGateway)[0].NextHop}} });
        ConvertTo-Json -Compress -InputObject $list""")
    for item in json.loads(raw):
        addr=ipaddress.ip_address(item['ip'])
        if any(addr in ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
            return item,ipaddress.ip_network(f"{addr}/{int(item['bits'])}",strict=False)
    raise RuntimeError('No active home Ethernet or Wi-Fi interface.')


def router_mac(nic):
    raw=ps("""$row=Get-NetNeighbor -InterfaceIndex ([int]$env:REEL_ARG_index) -IPAddress $env:REEL_ARG_gateway -ErrorAction SilentlyContinue |
      Where-Object {$_.State -in 'Reachable','Stale','Delay','Probe','Permanent'}|Select-Object -First 1;
      if($row){[string]$row.LinkLayerAddress}""",index=nic['index'],gateway=nic['gateway'])
    return canonical_mac(raw)


def rule(name,python,port):
    # Validate protocol, port and executable before editing an existing firewall rule.
    value=ps("""try { $r=Get-NetFirewallRule -Name $env:REEL_ARG_name -ErrorAction Stop }
      catch { if($_.CategoryInfo.Category -eq 'ObjectNotFound'){Write-Output ''; return}; throw }
      if($r){ $p=$r|Get-NetFirewallPortFilter; $a=$r|Get-NetFirewallApplicationFilter;
        [pscustomobject]@{program=$a.Program;port=$p.LocalPort;protocol=[string]$p.Protocol;direction=[string]$r.Direction;
        action=[string]$r.Action;addresses=@(($r|Get-NetFirewallAddressFilter).RemoteAddress)}|ConvertTo-Json -Compress }""",name=name)
    if not value:return None
    r=json.loads(value)
    if isinstance(r['port'],list) and len(r['port'])==1:r['port']=r['port'][0]
    if (os.path.normcase(os.path.expandvars(r['program']))!=os.path.normcase(str(python)) or str(r['port'])!=str(port)
        or r['protocol']!='TCP' or r['direction']!='Inbound' or r['action']!='Allow'):
        raise RuntimeError('Unexpected existing firewall rule '+name)
    return r['addresses']


def set_rule(name,addresses):
    ps("Set-NetFirewallRule -Name $env:REEL_ARG_name -RemoteAddress ($env:REEL_ARG_ips -split ',') -ErrorAction Stop | Out-Null",
       name=name,ips=','.join(addresses))


def compatible_release(settings):
    if read(Path(settings['install'])/'data/household/switching.json',{}).get('until',0)>time.time():return False
    try:
        with urllib.request.urlopen('http://127.0.0.1:'+str(int(settings['port']))+'/api/status',timeout=3) as response:
            core=json.load(response)
        if not core.get('features',{}).get('householdQuality'):return False
        with urllib.request.urlopen('http://127.0.0.1:'+str(int(settings['companionPort']))+'/tv/release.json',timeout=3) as response:
            return json.load(response).get('version')==core['version']
    except (OSError,KeyError,ValueError):return False


def network(settings):
    statepath=ROOT/'network-status.json';state=read(statepath,{})
    target=Path(settings['install']);folder=target/'data/household'
    nic,subnet=physical_network();own=nic['ip'];pinned=settings['home']
    if not (pinned['guid']==nic['guid'] and pinned['ip']==own and pinned['subnet']==str(subnet) and pinned['router']==router_mac(nic)):
        raise RuntimeError('The enrolled home interface and router could not be verified.')
    python=target/'python/python.exe'
    approved=read(folder/'approved.json',{}).get('phones',[])
    phones=rule('Reel-HomePhones',python,settings['port'])
    if phones is not None and not all(local_ip(a,subnet,own) for a in phones):
        raise RuntimeError('The existing phone rule contains non-household addresses.')
    devices={r['kind']:r for r in state.get('devices',[]) if r.get('kind') in KINDS}
    trigger=read(folder/'discover.json',{}).get('requested',0)
    if time.time()-state.get('lastSearch',0)>240 or trigger!=state.get('request'):
        discover(own);state['lastSearch']=time.time();state['request']=trigger
    neighbors=json.loads(ps("""ConvertTo-Json -Compress -InputObject @(Get-NetNeighbor -AddressFamily IPv4 -InterfaceIndex ([int]$env:REEL_ARG_index) |
      Where-Object {$_.State -in 'Reachable','Stale','Delay','Probe','Permanent'} | Select-Object IPAddress,LinkLayerAddress)""",index=nic['index']))
    found={}
    for n in neighbors:
        mac=canonical_mac(n.get('LinkLayerAddress'))
        if mac and local_ip(n.get('IPAddress'),subnet,own):found.setdefault(mac,set()).add(n['IPAddress'])
    pins=read(folder/'pins.json',{})
    rules={k:rule(name,settings['tvPython'],settings['companionPort']) for k,name in KINDS.items()}
    reserved={a for addresses in rules.values() for a in (addresses or [])}
    pending={ip for ip in approved if local_ip(ip,subnet,own) and ip not in reserved}
    if pending.difference(phones or []):
        updated=sorted(set(phones or [])|pending)
        if phones is None:
            ps("""New-NetFirewallRule -Name 'Reel-HomePhones' -DisplayName 'Reel - home Wi-Fi phones only' -Direction Inbound -Action Allow -Protocol TCP -LocalPort ([int]$env:REEL_ARG_port) -Program $env:REEL_ARG_python -LocalAddress $env:REEL_ARG_home -RemoteAddress ($env:REEL_ARG_ips -split ',') -InterfaceAlias $env:REEL_ARG_alias -Profile Any -EdgeTraversalPolicy Block | Out-Null""",port=settings['port'],python=python,home=own,ips=','.join(updated),alias=nic['alias'])
        else:set_rule('Reel-HomePhones',updated)
        phones=updated
    for kind,name in KINDS.items():
        entries=rules[kind]
        if not entries or len(entries)!=1 or not local_ip(entries[0],subnet,own):continue
        old=entries[0];dev=devices.get(kind,{'kind':kind,'original':old,'address':old,'mac':''})
        if not dev['mac']:
            pin=pins.get(kind,{})
            mac=canonical_mac(pin.get('mac'))
            if mac and pin.get('address')==old and old in found.get(mac,set()):dev['mac']=mac
        addresses=found.get(dev['mac'],set())
        if len(addresses)==1:
            new=next(iter(addresses))
            if new!=old and new not in reserved and new not in (phones or []):
                set_rule(name,[new]);reserved.add(new);dev['address']=new
            elif new==old:dev['address']=old
        devices[kind]=dev
    state.update(devices=list(devices.values()),phones=phones or [],homeVerified=True,checkedAt=time.time(),updated=datetime.now().isoformat(timespec='seconds'),message='Home network checked')
    save(statepath,state)


def signed_in_launcher(task, root):
    launcher = re.fullmatch(r'//B\s+//NoLogo\s+"([^"]+)"', task['args'], re.I)
    return (Path(task['exe']) == SYSTEM/'wscript.exe' and launcher is not None
            and Path(launcher[1]).resolve() == root/'.runtime/reel-tv-hidden-launcher.vbs')


def companion_settings(install):
    tasks = json.loads(ps(r"""$rows = @(Get-ScheduledTask -TaskPath '\' | Where-Object {
          $_.TaskName -in $env:REEL_ARG_boot,$env:REEL_ARG_signin -and $_.Settings.Enabled
        } | ForEach-Object {
          $actions = @($_.Actions)
          if ($actions.Count -ne 1) { throw 'Expected one companion task action.' }
          $a = $actions[0]; $p = $_.Principal
          $owner = ([Security.Principal.NTAccount]$p.UserId).Translate([Security.Principal.SecurityIdentifier]).Value
          $triggers=@($_.Triggers)
          $logonOnly=$triggers.Count -eq 1 -and $triggers[0].CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' -and -not $triggers[0].Repetition.Interval
          [pscustomobject]@{name=$_.TaskName; exe=$a.Execute; args=$a.Arguments; cwd=$a.WorkingDirectory;
            state=[string]$_.State; logonOnly=$logonOnly;
            own=($owner -eq [Security.Principal.WindowsIdentity]::GetCurrent().User.Value);
            logon=[string]$p.LogonType; level=[string]$p.RunLevel}
        }); ConvertTo-Json -InputObject $rows -Compress""", boot=BOOT_TASK, signin=SIGN_IN_TASK))
    by_name = {task['name']: task for task in tasks}
    fallback = None
    if len(tasks) == 1:
        task = tasks[0]
    elif (set(by_name) == {BOOT_TASK, SIGN_IN_TASK} and by_name[BOOT_TASK]['state'] == 'Running'
          and by_name[SIGN_IN_TASK]['state'] == 'Ready' and by_name[SIGN_IN_TASK]['logonOnly']):
        task, fallback = by_name[BOOT_TASK], by_name[SIGN_IN_TASK]
    else:
        raise RuntimeError('Cannot identify a single active Reel TV companion task.')
    exe, args = Path(task['exe']), task['args']
    live_ports = None
    if task['name'] == SIGN_IN_TASK:
        if not task['own'] or task['logon'] != 'Interactive' or task['level'] != 'Limited':
            raise RuntimeError('The signed-in task must run as the installation owner with limited privileges.')
        if exe == SYSTEM/'wscript.exe':
            # Read the gateway command line from the running child. Never execute the launcher during discovery.
            root = Path(task['cwd']).resolve(strict=True)
            if not signed_in_launcher(task, root):
                raise RuntimeError('Unrecognized signed-in companion launcher.')
            listeners = json.loads(ps("""$rows = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
                $_.ExecutablePath -eq $env:REEL_ARG_python -and $_.SessionId -gt 0
              } | ForEach-Object {
                $child = $_; $parent = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $child.ParentProcessId)
                if ($parent -and $parent.ExecutablePath -eq $env:REEL_ARG_hostexe -and
                    $parent.CommandLine -match $env:REEL_ARG_parentPattern) {
                  $ports = @(Get-NetTCPConnection -State Listen -OwningProcess $child.ProcessId -ErrorAction SilentlyContinue |
                    Select-Object -ExpandProperty LocalPort -Unique)
                  [pscustomobject]@{args=$child.CommandLine; ports=$ports}
                }
              }); ConvertTo-Json -InputObject $rows -Compress""",
                python=str(install/'python/python.exe'), hostexe=str(exe),
                parentPattern=r'^(?:"'+re.escape(str(exe))+r'"|'+re.escape(str(exe))+r')\s+'+re.escape(args)+r'\s*$'))
            if len(listeners) != 1:
                raise RuntimeError('Sign in and start the existing Reel TV companion before installing.')
            exe, args = install/'python/python.exe', listeners[0]['args']
            live_ports = listeners[0]['ports']
        elif exe != install/'python/python.exe':
            raise RuntimeError('Unrecognized signed-in companion executable.')
    gateway = re.search(r'(?:^|\s)"([^"]*gateway\.py)"(?:\s|$)', args, re.I)
    if not gateway or Path(gateway[1]).name.lower() != 'gateway.py':
        raise RuntimeError('Cannot identify the companion runtime directory.')
    tv = Path(gateway[1]).resolve(strict=True).parent
    port_arg = re.search(r'(?:^|\s)--port\s+(\d+)(?:\s|$)', args)
    port = int(port_arg[1]) if port_arg else 8098
    if fallback:
        if (not fallback['own'] or fallback['level'] != 'Limited' or fallback['logon'] != 'Interactive'
                or Path(fallback['cwd']).resolve() != tv
                or not (signed_in_launcher(fallback, tv) or
                        (Path(fallback['exe']) == exe and fallback['args'] == args))):
            raise RuntimeError('The idle sign-in task does not match the running boot companion.')
        owns_port = ps("""$connections=@(Get-NetTCPConnection -LocalPort ([int]$env:REEL_ARG_port) -State Listen)
          $ids=@($connections | Select-Object -ExpandProperty OwningProcess -Unique)
          if($ids.Count -ne 1){throw 'Expected one listening companion.'}
          $p=Get-CimInstance Win32_Process -Filter ("ProcessId=" + $ids[0])
          $matchesAction=($p.SessionId -eq 0 -and $p.ExecutablePath -eq $env:REEL_ARG_exe -and
            $p.CommandLine -match $env:REEL_ARG_pattern)
          Write-Output $matchesAction""", port=port, exe=str(exe),
            pattern=r'^(?:"'+re.escape(str(exe))+r'"|'+re.escape(str(exe))+r')\s+'+re.escape(args)+r'\s*$')
        if owns_port != 'True':
            raise RuntimeError('The running boot task does not own the companion port.')
    if task['name'] == SIGN_IN_TASK:
        if tv != Path(task['cwd']).resolve(strict=True):
            raise RuntimeError('Signed-in task working directory does not match the gateway.')
        if live_ports is not None and port not in live_ports:
            raise RuntimeError('Signed-in gateway does not own its configured listening port.')
    return dict(companionTask=task['name'], companion=str(tv), companionPort=port, tvPython=str(exe))


def control(mode):
    settings = read(ROOT/'settings.json', {})
    name = settings.get('companionTask', BOOT_TASK)  # Existing installations used the boot task.
    if name not in (BOOT_TASK, SIGN_IN_TASK):
        raise RuntimeError('Unrecognized registered companion task.')
    if mode in ('Stop', 'Companion'):
        ps(r"""$job=Get-ScheduledTask -TaskPath '\' -TaskName $env:REEL_ARG_name
          if($job.State -eq 'Running'){Stop-ScheduledTask -InputObject $job}
          $deadline=(Get-Date).AddSeconds(20)
          do {
            $job=Get-ScheduledTask -TaskPath '\' -TaskName $env:REEL_ARG_name
            $listener=Get-NetTCPConnection -State Listen -LocalPort ([int]$env:REEL_ARG_port) -ErrorAction SilentlyContinue
            if($job.State -ne 'Running' -and -not $listener){Write-Output 'Stopped';return}
            Start-Sleep -Milliseconds 250
          } while((Get-Date) -lt $deadline)
          throw 'The companion is still running.'""", name=name, port=settings['companionPort'])
    if mode == 'Stop':
        ps("""$svc=Get-Service ReelMedia;if($svc.Status -ne 'Stopped'){Stop-Service ReelMedia -ErrorAction Stop;$svc.WaitForStatus('Stopped',[TimeSpan]::FromSeconds(50))}""")
    if mode == 'Start':
        ps("""$svc=Get-Service ReelMedia;if($svc.Status -ne 'Running'){Start-Service ReelMedia -ErrorAction Stop;$svc.WaitForStatus('Running',[TimeSpan]::FromSeconds(50))}""")
    if mode in ('Start', 'Companion'):
        ps(r"""Start-ScheduledTask -TaskPath '\' -TaskName $env:REEL_ARG_name""", name=name)


def register(name,exe,arguments,limited=False,recurring=False):
    ps("""$action=New-ScheduledTaskAction -Execute $env:REEL_ARG_exe -Argument $env:REEL_ARG_args;
      $identity=[Security.Principal.WindowsIdentity]::GetCurrent();
      if($env:REEL_ARG_limited -eq 'yes'){$principal=New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType S4U -RunLevel Limited}
      else {$principal=New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest}
      $opts=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30);
      $params=@{TaskName=$env:REEL_ARG_name;Action=$action;Principal=$principal;Settings=$opts;Force=$true}
      if($env:REEL_ARG_every -eq 'yes'){$params.Trigger=New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 1)}
      Register-ScheduledTask @params | Out-Null;
      if($env:REEL_ARG_name -in 'Reel Household Start','Reel Household Stop','Reel Household Companion'){
        $service=New-Object -ComObject Schedule.Service;$service.Connect();$task=$service.GetFolder('\\').GetTask($env:REEL_ARG_name);
        $task.SetSecurityDescriptor(('D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGX;;;'+$identity.User.Value+')'),0)
      }""",name=name,exe=exe,args=arguments,limited='yes' if limited else 'no',every='yes' if recurring else 'no')


def install(bundle):
    if not ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Open the installer from an administrator terminal.')
    if not bundle.is_file():raise RuntimeError('Release zip missing.')
    runtime=read(Path(os.environ['ProgramData'])/'ReelMediaService/service-settings.json',{})
    install=Path(runtime['InstallDir']).resolve(strict=True)
    cfg=read(install/'reel-config.json',{})
    if not cfg.get('AllowLan'):raise RuntimeError('Enable Reel home Wi-Fi access before installing household maintenance.')
    companion=companion_settings(install)
    workspace=Path(os.environ['LOCALAPPDATA'])/'ReelHouseholdUpdates'
    workspace.mkdir(exist_ok=True)
    sid=ps("[Security.Principal.WindowsIdentity]::GetCurrent().User.Value")
    subprocess.run([str(SYSTEM/'icacls.exe'),str(workspace),'/inheritance:r','/grant:r','*'+sid+':(OI)(CI)F','*S-1-5-18:(OI)(CI)F','*S-1-5-32-544:(OI)(CI)F'],check=True)
    config=dict(install=str(install),port=int(cfg['Port']),workspace=str(workspace),enrollPort=8101,**companion)
    shutil.copyfile(Path(__file__).resolve().parents[1]/'LICENSE', ROOT/'LICENSE')
    for name in ('household_updates.py','household_windows.py'):
        shutil.copyfile(Path(__file__).parent/name,ROOT/name)
    home,subnet=physical_network()
    router=router_mac(home)
    if not router:raise RuntimeError('Could not verify the home router on the active interface.')
    config['home']=dict(guid=home['guid'],ip=home['ip'],subnet=str(subnet),router=router)
    save(ROOT/'settings.json',config)
    python=install/'python/python.exe'
    rule('Reel-HomePhones',python,config['port'])  # Validate a pre-existing rule before using it.
    existing=rule('Reel-Household-Enrollment',python,8101)
    if existing is None:
        ps("""New-NetFirewallRule -Name 'Reel-Household-Enrollment' -DisplayName 'Reel household enrollment only' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8101 -Program $env:REEL_ARG_python -LocalAddress $env:REEL_ARG_home -RemoteAddress $env:REEL_ARG_subnet -InterfaceAlias $env:REEL_ARG_alias -Profile Any -EdgeTraversalPolicy Block | Out-Null""",
          python=str(python),home=home['ip'],subnet=str(subnet),alias=home['alias'])
    runner=ROOT/'runtime/python.exe'
    for mode in ('Start','Stop','Companion','Network'):
        register('Reel Household '+mode,str(runner),f'-I "{ROOT/"household_windows.py"}" {mode.lower()}',recurring=mode=='Network')
    register('Reel Household Updates',str(runner),f'-I "{ROOT/"household_updates.py"}" tick "{ROOT/"settings.json"}"',limited=True,recurring=True)
    inbox=workspace/'inbox';inbox.mkdir(exist_ok=True)
    tmp=inbox/'incoming.tmp';shutil.copyfile(bundle,tmp);os.replace(tmp,inbox/bundle.name)
    print('Household maintenance registered. Staged release in',inbox)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('mode',choices=['install','start','stop','companion','network'])
    cli.add_argument('bundle',nargs='?',type=Path)
    args=cli.parse_args()
    if args.mode=='install':install(args.bundle)
    elif args.mode=='network':
        try:
            settings=read(ROOT/'settings.json',{})
            if compatible_release(settings):network(settings)
        except Exception as error:
            state=read(ROOT/'network-status.json',{})
            state.update(homeVerified=False,message='Network maintenance needs attention: '+str(error)[:250],updated=datetime.now().isoformat(timespec='seconds'))
            save(ROOT/'network-status.json',state);raise
    else:control(args.mode.title())
