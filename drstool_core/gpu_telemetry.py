"""Opt-in GPU telemetry of a recorded session (``drstool --record … --telemetry``).

Once a second temperature, power, clocks, load, VRAM and the reasons that hold the clocks down
are read through NVIDIA's NVML library and appended to a CSV next to the session record.

The reading runs in a process of its own (this file, started with ``python -I``): a missing,
hanging or crashing library ends the telemetry and never the game or its supervisor. That
process must therefore not import anything from this package.
"""
from __future__ import annotations

import csv
import ctypes
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Iterable, List, Optional

LIBRARY = 'libnvidia-ml.so.1'
COLUMNS = ('time', 'gpu', 'pci', 'name', 'temp_c', 'power_w', 'gpu_clock_mhz', 'mem_clock_mhz', 'gpu_load',
           'vram_used_mib', 'vram_total_mib', 'reasons')
MAX_SAMPLES = 100_000              # a bit more than a day
EXIT_UNAVAILABLE = 3

# nvmlClocksEventReasons bits (nvml.h); the older names say "throttle" instead of "event".
REASONS = {0x1: 'idle', 0x2: 'application-clocks', 0x4: 'power-limit', 0x8: 'hw-slowdown', 0x10: 'sync-boost',
           0x20: 'sw-thermal', 0x40: 'hw-thermal', 0x80: 'power-brake', 0x100: 'display-clocks',
           0x200: 'board-limit', 0x400: 'reliability'}
# Reasons that mean the card slowed down on its own account.
SLOWED = ('power-limit', 'hw-slowdown', 'sw-thermal', 'hw-thermal', 'power-brake', 'board-limit', 'reliability')


class _Memory(ctypes.Structure):
    _fields_ = [('total', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


class _Utilization(ctypes.Structure):
    _fields_ = [('gpu', ctypes.c_uint), ('memory', ctypes.c_uint)]


class _PciInfo(ctypes.Structure):
    _fields_ = [('busIdLegacy', ctypes.c_char * 16), ('domain', ctypes.c_uint), ('bus', ctypes.c_uint),
                ('device', ctypes.c_uint), ('pciDeviceId', ctypes.c_uint), ('pciSubSystemId', ctypes.c_uint),
                ('busId', ctypes.c_char * 32)]


class _TemperatureV1(ctypes.Structure):
    _fields_ = [('version', ctypes.c_uint), ('sensorType', ctypes.c_uint), ('temperature', ctypes.c_int)]


class Nvml:
    """The few NVML calls needed here. A function the driver lacks, or an error, gives None."""

    def __init__(self, library=None):
        self._lib = ctypes.CDLL(LIBRARY) if library is None else library
        if self._call('nvmlInit_v2') is None:
            raise OSError('NVML could not be initialised')
        count = ctypes.c_uint()
        self.devices = []
        if self._call('nvmlDeviceGetCount_v2', ctypes.byref(count)) is not None:
            for index in range(count.value):
                handle = ctypes.c_void_p()
                if self._call('nvmlDeviceGetHandleByIndex_v2', ctypes.c_uint(index), ctypes.byref(handle)) is not None:
                    self.devices.append((index, handle, self._pci(handle), self._name(handle)))
        if not self.devices:
            raise OSError('NVML reports no GPU')

    def close(self):
        self._call('nvmlShutdown')

    def _call(self, name: str, *args) -> Optional[bool]:
        try:
            function = getattr(self._lib, name)
        except AttributeError:
            return None
        return True if function(*args) == 0 else None

    def _uint(self, name: str, *args, kind=ctypes.c_uint) -> Optional[int]:
        value = kind()
        return value.value if self._call(name, *args, ctypes.byref(value)) else None

    def _pci(self, handle) -> str:
        info = _PciInfo()
        if not self._call('nvmlDeviceGetPciInfo_v3', handle, ctypes.byref(info)):
            return ''
        return f'{info.domain:04x}:{info.bus:02x}:{info.device:02x}'

    def _name(self, handle) -> str:
        text = ctypes.create_string_buffer(96)
        ok = self._call('nvmlDeviceGetName', handle, text, ctypes.c_uint(len(text)))
        return text.value.decode('utf-8', 'replace') if ok else ''

    def _temperature(self, handle) -> Optional[int]:
        value = self._uint('nvmlDeviceGetTemperature', handle, ctypes.c_uint(0))
        if value is None:                        # deprecated since NVML 13
            new = _TemperatureV1(version=ctypes.sizeof(_TemperatureV1) | 1 << 24)
            if self._call('nvmlDeviceGetTemperatureV', handle, ctypes.byref(new)):
                value = new.temperature
        return value

    def sample(self) -> List[dict]:
        rows = []
        for index, handle, pci, name in self.devices:
            power = self._uint('nvmlDeviceGetPowerUsage', handle)
            memory, load = _Memory(), _Utilization()
            has_memory = self._call('nvmlDeviceGetMemoryInfo', handle, ctypes.byref(memory))
            has_load = self._call('nvmlDeviceGetUtilizationRates', handle, ctypes.byref(load))
            reasons = None
            for function in ('nvmlDeviceGetCurrentClocksEventReasons', 'nvmlDeviceGetCurrentClocksThrottleReasons'):
                reasons = self._uint(function, handle, kind=ctypes.c_ulonglong)
                if reasons is not None:
                    break
            rows.append({
                'gpu': index, 'pci': pci, 'name': name, 'temp_c': self._temperature(handle),
                'power_w': None if power is None else round(power / 1000, 1),
                'gpu_clock_mhz': self._uint('nvmlDeviceGetClockInfo', handle, ctypes.c_uint(0)),
                'mem_clock_mhz': self._uint('nvmlDeviceGetClockInfo', handle, ctypes.c_uint(2)),
                'gpu_load': load.gpu if has_load else None,
                'vram_used_mib': memory.used >> 20 if has_memory else None,
                'vram_total_mib': memory.total >> 20 if has_memory else None,
                'reasons': None if reasons is None else f'0x{reasons:x}'})
        return rows


def sample_loop(path: str, interval: float = 1.0, *, library=None, parent: Optional[int] = None,
                limit: int = MAX_SAMPLES) -> int:
    """Append samples until the parent process ends (or `limit` is reached)."""
    try:
        nvml = Nvml(library)
    except OSError as ex:
        print(ex, file=sys.stderr)
        return EXIT_UNAVAILABLE
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, COLUMNS)
        writer.writeheader()
        due = time.monotonic()
        for _ in range(limit):
            now = round(time.time(), 2)
            for row in nvml.sample():
                writer.writerow({'time': now, **row})
            f.flush()
            due += interval
            time.sleep(max(0.0, due - time.monotonic()))
            due = max(due, time.monotonic() - interval)       # after a suspend: do not catch up
            if parent is not None and os.getppid() != parent:
                break
    nvml.close()
    return 0


def telemetry_path(sessions_dir: Path, session_id: str) -> Path:
    return Path(sessions_dir) / f'{session_id}.telemetry.csv'


class Recorder:
    """Runs the sampler next to a game. No method raises: telemetry is never worth a lost session."""

    def __init__(self, path: Path, interval: float = 1.0):
        self.path, self.interval = Path(path), interval
        self.reason = ''
        self._process: Optional[subprocess.Popen] = None

    def start(self) -> 'Recorder':
        try:
            self._process = subprocess.Popen(
                [sys.executable, '-I', str(Path(__file__).resolve()), str(self.path), str(self.interval),
                 str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                start_new_session=True)               # Ctrl+C belongs to the game
        except OSError as ex:
            self.reason = str(ex)
        return self

    def stop(self) -> dict:
        """End the sampler and return the summary for the session record."""
        process, self._process = self._process, None
        if process is not None:
            try:
                if process.poll() is None:
                    process.terminate()
                _out, error = process.communicate(timeout=3)
                if process.returncode not in (0, -15):
                    text = error.decode('utf-8', 'replace').strip()
                    self.reason = text.splitlines()[-1][:200] if text else f'sampler ended with {process.returncode}'
            except subprocess.TimeoutExpired:         # stuck in the driver: leave it to the kernel
                process.kill()
                self.reason = 'sampler did not answer'
            except (OSError, ValueError) as ex:
                self.reason = str(ex)
        try:
            gpus = summarise(read(self.path))
        except (OSError, ValueError, csv.Error):
            gpus = []
        if not gpus:
            return {'status': 'unavailable', 'reason': self.reason or 'no samples'}
        out = {'status': 'ok', 'file': self.path.name, 'gpus': gpus}
        if self.reason:
            out['reason'] = self.reason
        return out


def _number(text) -> Optional[float]:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def reason_names(value) -> List[str]:
    """'0x24' -> ['power-limit', 'sw-thermal']; bits this version does not know are left out."""
    try:
        bits = int(str(value), 0)
    except ValueError:
        return []
    return [name for bit, name in REASONS.items() if bits & bit]


def read(path: Path) -> List[dict]:
    """Samples of a telemetry CSV; a cut-off last line is skipped."""
    rows = []
    with open(path, encoding='utf-8', errors='replace', newline='') as f:
        for row in csv.DictReader(f):
            stamp = _number(row.get('time'))
            if stamp is None or row.get('reasons') is None:
                continue
            out = {'time': stamp, 'gpu': int(_number(row['gpu']) or 0), 'pci': row['pci'], 'name': row['name']}
            out.update({key: _number(row[key]) for key in COLUMNS[4:-1]})
            out['reasons'] = reason_names(row['reasons']) if row['reasons'] else None
            rows.append(out)
    return rows


def summarise(rows: Iterable[dict]) -> List[dict]:
    """Per GPU: peaks, median clock, and in how many samples each reason held the clocks down."""
    by_gpu: dict = {}
    for row in rows:
        by_gpu.setdefault(row['gpu'], []).append(row)
    out = []
    for index, samples in sorted(by_gpu.items()):
        def values(key):
            return [s[key] for s in samples if s[key] is not None]
        entry = {'gpu': index, 'name': samples[0]['name'], 'samples': len(samples)}
        for name, key, pick in (('temp_max_c', 'temp_c', max), ('power_max_w', 'power_w', max),
                                ('gpu_clock_median_mhz', 'gpu_clock_mhz', median), ('gpu_load_median', 'gpu_load', median),
                                ('vram_max_mib', 'vram_used_mib', max), ('vram_total_mib', 'vram_total_mib', max)):
            found = values(key)
            if found:
                entry[name] = pick(found)
        entry['reasons'] = dict(Counter(r for s in samples for r in s['reasons'] or ()))
        out.append(entry)
    return out


def slowed_share(entry: dict) -> dict:
    """{reason: share of the samples} for the reasons that mean the card slowed itself down."""
    total = entry.get('samples') or 0
    return {r: n / total for r, n in (entry.get('reasons') or {}).items() if r in SLOWED and total}


def around(rows: Iterable[dict], when: float, seconds: float = 30, pci: str = '') -> List[dict]:
    """Samples within `seconds` of `when`, only of the card at `pci` when that card was sampled."""
    near = [r for r in rows if abs(r['time'] - when) <= seconds]
    wanted = pci.lower().rsplit('.', 1)[0]
    if wanted.count(':') == 1:
        wanted = f'0000:{wanted}'
    return [r for r in near if r['pci'] == wanted] or near


def attach_to_events(report: dict, sessions_dir: Path, session: dict, seconds: float = 30) -> dict:
    """Give every Xid event of a kernel_events.correlate() report the samples around it."""
    if (session.get('telemetry') or {}).get('status') != 'ok':
        return report
    try:
        rows = read(telemetry_path(sessions_dir, session['id']))
    except (OSError, ValueError, KeyError, csv.Error):
        return report
    for event in report.get('events', []):
        if event.get('category') == 'xid':
            event['telemetry'] = around(rows, event['timestamp'], seconds, event.get('pci_device') or '')
    return report


if __name__ == '__main__':
    sys.exit(sample_loop(sys.argv[1], float(sys.argv[2]), parent=int(sys.argv[3])))
