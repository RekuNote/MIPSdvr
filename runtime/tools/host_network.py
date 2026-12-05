"""The laptop's real network, presented to the original firmware.

The firmware runs in a private network namespace (slirp4netns, 10.0.2.100,
host reachable at 10.0.2.2). Its own network code (tivoapp
TvSystemLinuxNetworkIpV4Interface) runs /sbin/dhclient on eth0 and reads the
old ISC dhclient 2.x script stream from its output; DHCP cannot work here,
so it fell back to a self-assigned 169.254 address and showed that, with the
namespace's random MAC, in Settings > Network.

Before the firmware starts:
  * eth0 gets the laptop's real MAC, and the real IPv4 address/prefix as its
    primary ("eth0") address. 10.0.2.100 stays as a second address with its
    own label (eth0:h), so the firmware's SIOCSIFADDR on "eth0" never removes
    the address the host forwarding and gateway use.
  * <session>/etc/opente3-host-network holds the real address, netmask,
    broadcast, router and DNS for the /sbin/dhclient stand-in
    (dhclient_script()), which reports them in dhclient's own format.
"""
import ipaddress
import os
import json
import subprocess


def _json(*command):
    return json.loads(subprocess.check_output(command, text=True, timeout=10) or '[]')


def real():
    """Dict describing the laptop's current default IPv4 connection, or None."""
    try:
        route = _json('ip', '-j', 'route', 'get', '1.1.1.1')[0]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    device = route.get('dev')
    if not device:
        return None
    addresses = _json('ip', '-j', '-4', 'addr', 'show', 'dev', device)
    info = next((a for entry in addresses for a in entry.get('addr_info', [])
                 if a.get('family') == 'inet' and a.get('local') == route.get('prefsrc')), None)
    if not info:
        return None
    link = _json('ip', '-j', 'link', 'show', 'dev', device)[0]
    network = ipaddress.ip_interface(f"{info['local']}/{info['prefixlen']}").network
    dns = []
    kind = 'ethernet'
    ssid = ''
    try:
        out = subprocess.check_output(['nmcli', '-t', '-f', 'GENERAL.TYPE,GENERAL.CONNECTION,IP4.DNS',
                                       'device', 'show', device], text=True, timeout=10)
        for line in out.splitlines():
            key, _, value = line.partition(':')
            if key == 'GENERAL.TYPE':
                kind = value
            elif key == 'GENERAL.CONNECTION':
                ssid = value
            elif key.startswith('IP4.DNS') and value:
                dns.append(value)
    except (OSError, subprocess.SubprocessError):
        pass
    if not dns:
        try:
            dns = [l.split()[1] for l in open('/etc/resolv.conf') if l.startswith('nameserver')]
        except OSError:
            dns = []
    return {'device': device, 'address': info['local'], 'prefix': info['prefixlen'],
            'netmask': str(network.netmask), 'broadcast': str(network.broadcast_address),
            'router': route.get('gateway', ''), 'dns': dns[:3], 'mac': link.get('address', ''),
            'type': kind, 'connection': ssid}


def start_pc_shares(namespace_pid, address=None):
    """PC shares for the original My Shows > Devices (tools/pc_share_beacon.py),
    inside the firmware's namespace; exits when the namespace's first process
    ends."""
    from pathlib import Path
    import os, sys
    helper = Path(__file__).with_name('pc_share_beacon.py')
    if not helper.is_file():
        return
    data = Path(os.environ.get('OPENTE3_TRANSLATION_DATA', '/var/lib/opente3'))
    subprocess.Popen(['nsenter', '--preserve-credentials', '-U', '-n', '-t', str(namespace_pid),
                      sys.executable, str(helper), str(namespace_pid), address or ''],
                     stdin=subprocess.DEVNULL, stdout=open(data / 'pc-shares.log', 'a'), stderr=subprocess.STDOUT,
                     start_new_session=True)


def protect_control_link(namespace_pid):
    """Keep setup/remote traffic alive when firmware configures base eth0.

    slirp initially labels 10.0.2.100 as eth0. Offline DHCP eventually sets
    that label to a link-local address, deleting the private control route.
    A separately labelled address survives those original network ioctls.
    Linux does not relabel an existing address with addr change/replace;
    recreate only this private address before the firmware starts.
    """
    enter=['nsenter','--preserve-credentials','-U','-n','-t',str(namespace_pid),'ip']
    def run(*args):
        return subprocess.run(enter+list(args),check=True,timeout=10,
                              capture_output=True,text=True)
    try:
        interfaces=json.loads(run('-j','-4','addr','show','dev','eth0').stdout)
        addresses=[address for interface in interfaces for address in interface.get('addr_info',[])
                   if address.get('family')=='inet' and address.get('local')=='10.0.2.100']
        protected=any(address.get('prefixlen')==24 and address.get('label')=='eth0:h'
                      for address in addresses)
        if not protected:
            for address in addresses:
                prefix=address.get('prefixlen')
                if type(prefix) is not int or not 0<=prefix<=32:
                    raise ValueError('Invalid private address prefix')
                run('addr','del','10.0.2.100/'+str(prefix),'dev','eth0')
            run('addr','add','10.0.2.100/24','dev','eth0','label','eth0:h')
        run('route','replace','default','via','10.0.2.2','dev','eth0')
    except (OSError,ValueError,TypeError,subprocess.SubprocessError) as error:
        # This is essential local transport, not optional display of host
        # network status. start_private_network must abort on its failure.
        raise RuntimeError('Could not establish the private control link') from error


def prepare(session, namespace_pid, wait=900, interval=3):
    """Give the private eth0 the real MAC and address; write the DHCP answer.

    When the laptop is not connected yet (e.g. its router is slow to answer
    DHCP after a restart), keep checking in the background and apply the same
    setup once it connects. Previously nothing was applied for the whole
    session: the TiVo's network screen waited on its DHCP step forever.
    """
    protect_control_link(namespace_pid)
    net = real()
    if not net:
        print('OPENTE3_HOST_NETWORK unavailable', flush=True)
        import threading, time
        def later():
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                time.sleep(interval)
                try:
                    if not os.path.isdir(f'/proc/{namespace_pid}'):
                        return
                    current = real()
                    if current:
                        _apply(session, namespace_pid, current)
                        return
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    print('OPENTE3_HOST_NETWORK_LATE_FAILED ' + type(error).__name__, flush=True)
                    return
        threading.Thread(target=later, name='Host network wait', daemon=True).start()
        return None
    return _apply(session, namespace_pid, net)


def _apply(session, namespace_pid, net):
    enter = ['nsenter', '--preserve-credentials', '-U', '-n', '-t', str(namespace_pid), 'ip']
    run = lambda *args: subprocess.run(enter + list(args), check=True, timeout=10, capture_output=True)
    run('link', 'set', 'eth0', 'down')
    if net['mac']:
        run('link', 'set', 'eth0', 'address', net['mac'])
    run('addr', 'flush', 'dev', 'eth0')
    run('link', 'set', 'eth0', 'up')
    run('addr', 'add', f"{net['address']}/{net['prefix']}", 'broadcast', net['broadcast'], 'dev', 'eth0')
    run('addr', 'add', '10.0.2.100/24', 'dev', 'eth0', 'label', 'eth0:h')
    # The firmware's Bonjour client (TvRendezvous) needs multicast on eth0 or
    # every mDNS send fails "Network is unreachable". PC shares are announced
    # with a TiVo Connect beacon from inside this namespace.
    run('link', 'set', 'eth0', 'multicast', 'on')  # slirp's tap lacks the flag
    run('route', 'replace', '224.0.0.0/4', 'dev', 'eth0')
    start_pc_shares(namespace_pid, net['address'])
    values = {'ip_address': net['address'], 'subnet_mask': net['netmask'],
              'broadcast_address': net['broadcast'],
              # The firmware's traffic leaves through slirp's gateway and DNS
              # forwarder, which use the laptop's real connection; the home
              # router itself cannot answer inside this private network.
              'routers': '10.0.2.2', 'domain_name_servers': '10.0.2.3'}
    (session / 'etc/opente3-host-network').write_text(
        ''.join(f'{key}="{value}"\n' for key, value in values.items()))
    (session / 'etc/opente3-host-network.json').write_text(json.dumps(net))
    print(f"OPENTE3_HOST_NETWORK {net['type']} {net['address']}/{net['prefix']}", flush=True)
    return net


def dhclient_script():
    """/sbin/dhclient stand-in (guest /bin/sh). Same output as ISC dhclient
    2.x writes for its client script: PREINIT, then BOUND with new_* values."""
    return r'''#!/bin/sh
# MIPSdvr: report the laptop's real network (tools/host_network.py).
iface=eth0
for a in "$@"; do case "$a" in -*) ;; *) iface="$a";; esac; done
emit() {
  # Exactly ISC dhclient 2.x script_init/script_write_params/script_go; tivoapp
  # (DoDhclientPipeRead) ends a script at the "exit" line and answers "%d\n".
  printf '#!/bin/sh\n\ninterface="%s"\nexport interface\n' "$iface"
  if [ -n "$2" ]; then
    while IFS='=' read -r key value; do
      [ -n "$key" ] || continue
      if [ "$key" = ip_address ]; then printf 'new_%s=%s\n' "$key" "$value"
      else printf 'new_%s=%s;\n' "$key" "$value"; fi
      printf 'export new_%s\n' "$key"
    done < /etc/opente3-host-network
  fi
  printf 'reason="%s"\nexport reason\n/etc/dhclient-script %s\nexit $?\n' "$1" "$iface"
}
# Like TiVo's dhclient, wait for tivoapp's answer after each script.
answer() { read -r reply; echo "$1 -> $reply" >> /run/opente3-dhclient.log; }
emit PREINIT; answer PREINIT
# The laptop may still be joining its network: wait for its address briefly.
n=0; while [ ! -f /etc/opente3-host-network ] && [ $n -lt 30 ]; do sleep 2; n=$((n+1)); done
if [ -f /etc/opente3-host-network ]; then emit BOUND 1; answer BOUND; else emit FAIL; answer FAIL; fi
exec sleep 2147483647
'''
