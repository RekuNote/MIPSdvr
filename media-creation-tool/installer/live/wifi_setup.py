"""Bounded live-setup Wi-Fi activation with an owned, explicit NM profile.

Never reuse or remove a user's saved profile, and never put the passphrase in
process arguments or diagnostics. Profiles use NetworkManager's keyfile API:
https://networkmanager.dev/docs/api/latest/nm-settings-keyfile.html
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import uuid

PROFILE_DIR = Path('/etc/NetworkManager/system-connections')


@dataclass(frozen=True)
class WifiResult:
    connected: bool
    detail: str = ''


class WifiConfigurationError(ValueError):
    pass


def escaped(value):
    return str(value).replace('\\', '\\\\').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t').replace(' ', '\\s')


def safe_detail(value, password):
    value = str(value or '')
    for secret in sorted({password, escaped(password)}, key=len, reverse=True):
        if secret:
            value = value.replace(secret, '[redacted]')
    return ' '.join(value.split())[:240]


def failure_message(detail):
    """Translate activation failures for setup; raw redacted detail stays private.

    NetworkManager discards a rejected PSK and requests another secret. With
    no terminal secret agent, nmcli then reports that secrets were not
    provided; that is also the error reached after a mistyped password.
    """
    value = str(detail or '').lower()
    if any(text in value for text in ('secrets were required', 'no secrets', 'no-secrets',
                                      'passwd-file', 'wrong password', 'authentication failed',
                                      '4-way handshake', 'invalid psk')):
        return 'The Wi-Fi password was not accepted. Please try again.'
    if any(text in value for text in ('ssid was not found', 'no network with ssid', 'network could not be found')):
        return 'The Wi-Fi network could not be found. Move closer or choose another network.'
    if 'enterprise sign-in' in value:
        return 'This network requires enterprise sign-in, not just a Wi-Fi password.'
    if any(text in value for text in ('complete wi-fi password', 'wi-fi passwords need', 'unsupported character', 'valid wi-fi network name')):
        return str(detail)
    return 'The wireless connection could not be completed. Check the password and signal, then try again.'


def profile_text(ssid, password, hidden, security, identifier):
    if not ssid or '\0' in ssid or len(ssid.encode('utf-8')) > 32:
        raise WifiConfigurationError('Enter a valid Wi-Fi network name.')
    if '\0' in password:
        raise WifiConfigurationError('The Wi-Fi password contains an unsupported character.')
    security = (security or ('WPA2' if password else '')).upper()
    if '802.1X' in security or 'EAP' in security:
        raise WifiConfigurationError('This network requires enterprise sign-in, not just a Wi-Fi password.')
    # A decimal SSID byte list also preserves SSIDs resembling a byte list,
    # leading/trailing spaces, literal backslashes and non-ASCII characters.
    lines = ['[connection]', 'id=MIPSdvr Wi-Fi ' + identifier[:8],
             'uuid=' + identifier, 'type=wifi', 'autoconnect=false', '',
             '[wifi]', 'mode=infrastructure',
             'ssid=' + ''.join(str(byte) + ';' for byte in ssid.encode('utf-8')),
             'hidden=' + ('true' if hidden else 'false')]
    if 'WEP' in security:
        if not password:
            raise WifiConfigurationError('Enter the Wi-Fi password.')
        is_key = len(password) in (5, 13) or (len(password) in (10, 26) and re.fullmatch(r'[0-9a-fA-F]+', password))
        lines += ['', '[wifi-security]', 'key-mgmt=none',
                  'wep-key0=' + escaped(password), 'wep-key-flags=0',
                  'wep-key-type=' + ('1' if is_key else '2'), 'wep-tx-keyidx=0']
    elif 'OWE' in security and 'WPA' not in security:
        lines += ['', '[wifi-security]', 'key-mgmt=owe']
    elif 'WPA' in security or password:
        sae = 'WPA3' in security and not re.search(r'\bWPA[12]?\b', security.replace('WPA3', ''))
        size = len(password.encode('utf-8'))
        valid = (1 <= size <= 63) if sae else (8 <= size <= 63 or (size == 64 and re.fullmatch(r'[0-9a-fA-F]{64}', password)))
        if not valid:
            raise WifiConfigurationError('Enter the complete Wi-Fi password.' if sae else 'Wi-Fi passwords need 8–63 bytes, or a 64-digit hexadecimal key.')
        lines += ['', '[wifi-security]', 'key-mgmt=' + ('sae' if sae else 'wpa-psk'),
                  'psk=' + escaped(password), 'psk-flags=0']
    lines += ['', '[ipv4]', 'method=auto', '', '[ipv6]', 'method=auto', '']
    return '\n'.join(lines)


def connect_wifi(job, ssid, password, hidden, security=None):
    identifier = str(uuid.uuid4())
    path = PROFILE_DIR / ('opentivo-setup-' + identifier + '.nmconnection')
    created = False
    loaded = False
    success = False
    try:
        text = profile_text(ssid, password, hidden, security, identifier)
        job.check()
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        # O_EXCL confines cleanup to the file this attempt actually created.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            os.chmod(path, 0o600)
            stream.write(text)
        job.check()
        result = job.run(['nmcli', '--wait', '8', 'connection', 'load', str(path)],
                         capture_output=True, text=True, timeout=10)
        if result.returncode:
            return WifiResult(False, safe_detail(result.stderr or result.stdout, password) or 'The Wi-Fi profile could not be loaded.')
        loaded = True
        # Activating this UUID cannot pick an old failed profile for the SSID.
        result = job.run(['nmcli', '--wait', '45', 'connection', 'up', 'uuid', identifier],
                         capture_output=True, text=True, timeout=48)
        if result.returncode:
            return WifiResult(False, safe_detail(result.stderr or result.stdout, password) or 'The access point did not accept the connection.')
        result = job.run(['nmcli', '--wait', '5', 'connection', 'modify', 'uuid', identifier,
                          'connection.autoconnect', 'yes'], capture_output=True, text=True, timeout=7)
        if result.returncode:
            return WifiResult(False, safe_detail(result.stderr or result.stdout, password) or 'The connected Wi-Fi profile could not be saved.')
        job.check()
        success = True
        return WifiResult(True)
    except WifiConfigurationError as error:
        return WifiResult(False, str(error))
    finally:
        if created and not success:
            # Cleanup has its own short bound even when the setup job was
            # cancelled. Only this attempt's random UUID/file may be removed.
            if loaded:
                try:
                    subprocess.run(['nmcli', '--wait', '2', 'connection', 'delete', 'uuid', identifier],
                                   capture_output=True, timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
