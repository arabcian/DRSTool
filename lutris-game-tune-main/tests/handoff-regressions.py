"""DRSTool Lutris Game Tune non-root regression tests. Run from the repository root.
Exit code 1 = reproduced findings, 2 = invalid setup, 0 = no findings observed.
Uses throwaway copies and simulated nodes. Never install or use sudo.
"""
import ast
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

base = Path("lutris-game-tune-main")
if os.getuid() == 0 or os.geteuid() == 0 or not (base / "lutris-game-tune.sh").is_file():
    print("Run from DRSTool root as an ordinary user.")
    sys.exit(2)
raw = (base / "lutris-game-tune.sh").read_bytes()
findings = 0
def report(name, ok, observation):
    global findings
    findings += int(not ok)
    print(("OK   " if ok else "REPRO"), name, observation, flush=True)

setup = r"""
source ./fixture.sh
[[ "$GT_TEST_MODE" == 1 && "$STATE_DIR" == "$PWD/run" ]] || exit 99
LOG_LEVEL=ERROR
ensure_state_dir
mkdir -p profiles sys/fs/cgroup proc/sys/vm
mount() { return 1; }
mountpoint() { return 1; }
ensure_debugfs() { return 1; }
pgrep() { return 1; }
setpci() { return 1; }
nvidia-smi() { return 1; }
iw() { return 1; }
timeout() { return 124; }
SET_PCI_LATENCY=0
SET_WIFI_POWERSAVE=0
initial_ccd="$CCD_ISOLATION_ENABLED"
CCD_ISOLATION_ENABLED=0
"""
def probe(name, code, expected):
    with tempfile.TemporaryDirectory(dir="/tmp") as td:
        root = Path(td)
        src = re.sub(r'(?<![a-zA-Z0-9_])/(sys|proc|run/systemd|run/elogind)(?=/|")',
                     lambda m: td + m.group(), raw.decode())
        (root / "fixture.sh").write_text(src)
        p = subprocess.run(["bash", "--noprofile", "--norc", "-c", setup + code],
                           cwd=td, env={"GT_TEST_DIR": td, "PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                           text=True, capture_output=True, timeout=12)
        if p.returncode:
            print(name, "fixture error", p.stderr, p.stdout)
            sys.exit(2)
        observed = p.stdout.strip()
        report(name, observed == expected, f"{observed!r} (expected {expected!r})")

probe("control PRE/POST", r"""
echo 60 > proc/sys/vm/swappiness
apply_game_settings --global run-a
echo "$(cat proc/sys/vm/swappiness) $(_refcount_read)"
restore_game_settings run-a
echo "$(cat proc/sys/vm/swappiness) $(_refcount_read)"
""", "10 1\n60 0")
probe("H01 stale PRE", r"""
echo 60 > proc/sys/vm/swappiness
touch run/.applying
echo VM_SWAPPINESS=44 > run/.effective.conf
rc=0
apply_game_settings --global run-a || rc=$?
echo "$rc $(cat proc/sys/vm/swappiness) $(_refcount_read)"
""", "0 10 1")
probe("H01 old config if directory remains", r"""
touch run/.summary run/other
echo VM_SWAPPINESS=44 > run/.effective.conf
echo 60 > proc/sys/vm/swappiness
apply_game_settings --global run-a
cat proc/sys/vm/swappiness
""", "10")
probe("H02 summary write error", r"""
echo 60 > proc/sys/vm/swappiness
# Emulate an I/O error only for the summary (not the directory cleanup).
eval "$(declare -f _state_write | sed '1s/_state_write/real_state_write/')"
_state_write() { [[ "$1" != */.summary ]] || return 1; real_state_write "$@"; }
rc=0
apply_game_settings --global run-a || rc=$?
if (( rc == 0 )); then restore_game_settings run-a; fi
cat proc/sys/vm/swappiness
""", "60")
probe("H03 scx lock", r"""
mkdir -p sys/kernel/sched_ext
echo enabled > sys/kernel/sched_ext/state
SET_SCX_SCHED=1
printf '#!/bin/sh\nexec sleep 2\n' > scx_lavd
chmod 700 scx_lavd
PATH="$PWD:$PATH"
exec 9>lock
flock -n 9
_pid_start() { local stat; stat="$(cat "/proc/$1/stat")" || return 1; stat="${stat##*) }"; local -a f; read -ra f <<< "$stat"; printf "%s" "${f[19]}"; }
tune_scx_sched
[[ -s run/.scx_pid ]] || exit 97
exec 9>&-
if flock -n lock true; then echo free; else echo busy; fi
wait
""", "free")
probe("H04 PCI + NVIDIA + Wi-Fi + X3D", r"""
echo '0000:02:00.0 ff' > run/pci_latency
echo 0 > run/nvidia_persistence
echo wlan0 > run/wifi_powersave
find_x3d_vcache_path() { echo "$PWD/sys/x3d"; }
echo cache > "$(_save_name "$PWD/sys/x3d")"
restore_pci_latency || :
restore_nvidia_persistence || :
restore_wifi_powersave || :
restore_x3d_vcache || :
find run -type f | wc -l
""", "4")
probe("H04 dirty pair", r"""
v="$PWD/proc/sys/vm"
echo 20 > "$(_save_name "$v/dirty_ratio")"
echo 0 > "$(_save_name "$v/dirty_bytes")"
mkdir proc/sys/vm/dirty_ratio
restore_vm_dirty
find run -type f | wc -l
""", "2")
probe("H05 cpuset restore", r"""
mkdir -p sys/fs/cgroup/user.slice/cpuset.cpus
printf 'user.slice\t0-7\n' > run/.ccd_cpuset_saved
restore_constrained_cgroups || :
if [[ -s run/.ccd_cpuset_saved ]]; then echo retained; else echo lost; fi
""", "retained")
probe("H06 launcher origin", r"""
mkdir -p proc/123 sys/fs/cgroup/{theGood,user.slice}
echo '0::/user.slice' > proc/123/cgroup
printf '123 (game) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 12345 0\n' > proc/123/stat
move_pid_list_to_group "$CGROUP_V2_ROOT/theGood" 123 >/dev/null
[[ $(cat sys/fs/cgroup/theGood/cgroup.procs) == 123 ]]
if [[ -s run/.ccd_pid_origin ]]; then echo recorded; else echo missing; fi
""", "recorded")
probe("H07 invalid partition", r"""
CCD_ISOLATION_ENABLED=1
CCD_MONITOR_SECONDS=0
CCD_MONITOR_MODE=timed
detect_ccx_groups() { CCX_GROUPS=(0-3 4-7); }
mount() { echo "cgroup2 on $CGROUP_V2_ROOT type cgroup2"; }
echo cpuset > sys/fs/cgroup/cgroup.controllers
echo cpuset > sys/fs/cgroup/cgroup.subtree_control
mkdir -p sys/fs/cgroup/user.slice
echo 0-7 > sys/fs/cgroup/user.slice/cpuset.cpus
setup_cpuset_group() { return 2; }
move_root_level_procs() { echo '0 0'; }
move_launcher_tree_once() { echo '0 0 0'; }
apply_ccd_isolation || :
cat sys/fs/cgroup/user.slice/cpuset.cpus
""", "0-7")
probe("H08 NUMA range", r"""
mkdir -p sys/devices/system/node/node{0,1}
echo 0-7 > sys/devices/system/node/node0/cpulist
echo 8-15 > sys/devices/system/node/node1/cpulist
detect_mem_node_for_cpus 8-15
""", "1")
probe("H09 THP", r"""
echo THP_DEFRAG=defer+madvise > "$CONFIG_FILE"
load_config
echo "$THP_DEFRAG"
""", "defer+madvise")
probe("H10 WARN", r"""
LOG_LEVEL=WARN
warn 'visible' >/dev/null
if [[ -s "$LOG_FILE" ]]; then echo logged; else echo hidden; fi
""", "logged")
# Desired behavior: prevent ambiguous launches or provide tokens. Never pop an arbitrary record.
probe("H11 tokenless same launcher", r"""
_find_anchor() { echo '123 456'; }
refcount_inc >/dev/null
if refcount_inc >/dev/null; then echo duplicate; else echo rejected; fi
refcount_dec >/dev/null
refcount_dec
""", "rejected\n0")
probe("H12 missing config", r"""
CCD_ISOLATION_ENABLED="$initial_ccd"
load_config
echo "CCD_ISOLATION_ENABLED=$CCD_ISOLATION_ENABLED"
""", "CCD_ISOLATION_ENABLED=0")
gui = Path("drstool_gui/lgtune.py").read_text()
fn = next(node for node in ast.parse(gui).body if isinstance(node, ast.FunctionDef) and node.name == "merge_lgtune_config")
ns = {"re": re}
exec(compile(ast.Module(body=[fn], type_ignores=[]), "<merge fixture>", "exec"), ns)
original = "# keep\nCCD_MONITOR_INTERVAL=9\nCCD_MONITOR_MODE=timed\nLRU_GEN_ENABLED=3\nSCHED_MIGRATION_COST_NS=400000\nSCHED_MIN_BASE_SLICE_NS=2000000\nSCHED_NR_MIGRATE=15\nVM_COMPACTION_PROACTIVENESS=5\nVM_STAT_INTERVAL=33\nVM_WATERMARK_BOOST_FACTOR=8\nFUTURE_SETTING=abc\nVM_SWAPPINESS=15\n"
merged = ns["merge_lgtune_config"](original, {"VM_SWAPPINESS": "20"})
report("H13 GUI preserves unknown keys", merged == original.replace("VM_SWAPPINESS=15", "VM_SWAPPINESS=20"), str(merged == original.replace("VM_SWAPPINESS=15", "VM_SWAPPINESS=20")))
# A child in a new process group survives its launcher. Synchronize using
# files, so the observation does not depend on small timing differences.
import runpy
import time
session = base / "lgtune-session.py"
run = runpy.run_path(str(session))['run']
with tempfile.TemporaryDirectory(dir="/tmp") as td:
    root = Path(td)
    wrapper = root / "mock-wrapper"
    wrapper.write_text("""#!/bin/sh
case "$1" in
PRE) exit 0 ;;
RUN) shift 3; exec "$@" ;;
POST) echo post >> "$(dirname "$0")/order" ;;
*) exit 2 ;;
esac
""")
    wrapper.chmod(0o700)
    extra = root / 'extra.py'
    extra.write_text("""from pathlib import Path
import subprocess, sys, time
folder = Path(__file__).parent
if len(sys.argv) == 1:
    subprocess.Popen([sys.executable, __file__, 'child'], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    for _ in range(200):
        if (folder / "ready").exists(): break
        time.sleep(.01)
    else: sys.exit(3)
else:
    (folder / 'ready').touch()
    time.sleep(.65)
    with (folder / 'order').open('a') as stream: print('child_done', file=stream)
""")
    if run([sys.executable, str(extra)], -10, wrapper=str(wrapper)) != 0:
        sys.exit(2)
    for _ in range(250):
        if (root/'order').exists() and 'child_done' in (root/'order').read_text():
            break
        time.sleep(.01)
    else:
        sys.exit(2)
    order = (root/'order').read_text().splitlines()
    report("H14 detached game", order == ['child_done', 'post'], ' -> '.join(order))

probe("H15 blocking CCD wait", r"""
CCD_ISOLATION_ENABLED=1
CCD_MONITOR_MODE=timed
CCD_MONITOR_SECONDS=2
detect_ccx_groups() { CCX_GROUPS=(0-3 4-7); }
mount() { echo "cgroup2 on $CGROUP_V2_ROOT type cgroup2"; }
echo cpuset > sys/fs/cgroup/cgroup.controllers
echo cpuset > sys/fs/cgroup/cgroup.subtree_control
setup_cpuset_group() { mkdir -p "$CGROUP_V2_ROOT/$1"; return 0; }
start_session_monitor() { :; }
move_root_level_procs() { echo '0 0'; }
move_launcher_tree_once() { echo '0 0 0'; }
sleep() { echo "waiting $1" >> trace; command sleep "$@"; }
apply_game_settings --global run-c
echo RUN >> trace
cat trace
""", "RUN")
probe("H16 unrecorded PCI write", r"""
SET_PCI_LATENCY=1
mkdir -p sys/bus/pci/devices/0000:02:00.0
echo 0x030000 > sys/bus/pci/devices/0000:02:00.0/class
echo 0x1234 > sys/bus/pci/devices/0000:02:00.0/vendor
echo 0xabcd > sys/bus/pci/devices/0000:02:00.0/device
setpci() {
    if [[ "$3" == latency_timer ]]; then return 1; fi
    echo "$3" > written
}
tune_pci_latency
if [[ -s written && ! -s run/pci_latency ]]; then echo no-backup; else echo safe; fi
""", "safe")
probe("H17 invalid dry-run profile", r"""
rc=0
dry_run missing > plan 2>/dev/null || rc=$?
if (( rc != 0 )); then echo refused; else echo accepted; fi
""", "refused")

probe("H04 partial PCI retry", r"""
echo '0000:02:00.0 ff' > run/pci_latency
echo '0000:03:00.0 aa' >> run/pci_latency
setpci() {
    if [[ "$3" == latency_timer ]]; then cat "$2.val"; return; fi
    [[ "$2" != 0000:03:00.0 || -f retry ]] || return 1
    echo "${3#*=}" > "$2.val"
    echo "$2" >> writes
}
restore_pci_latency || :
cat run/pci_latency
touch retry
restore_pci_latency
[[ ! -e run/pci_latency ]] && cat writes
""", "0000:03:00.0 aa\n0000:02:00.0\n0000:03:00.0")
probe("H16 backup failure prevents PCI mutation", r"""
SET_PCI_LATENCY=1
mkdir -p sys/bus/pci/devices/0000:02:00.0
echo 0x030000 > sys/bus/pci/devices/0000:02:00.0/class
echo 0x1234 > sys/bus/pci/devices/0000:02:00.0/vendor
echo 0xabcd > sys/bus/pci/devices/0000:02:00.0/device
setpci() { if [[ "$3" == latency_timer ]]; then echo ff; else touch written; fi; }
_state_append_line() { return 1; }
tune_pci_latency
[[ ! -e written ]] && echo safe
""", "safe")
probe("H05 recreated cgroup not modified", r"""
mkdir -p sys/fs/cgroup/user.slice
echo 4-7 > sys/fs/cgroup/user.slice/cpuset.cpus
printf 'user.slice\t0:1\t0-7\n' > run/.ccd_cpuset_saved
restore_constrained_cgroups || :
cat sys/fs/cgroup/user.slice/cpuset.cpus
[[ -s run/.ccd_cpuset_saved ]] && echo retained
""", "4-7\nretained")
probe("H19 reused PID never restored", r"""
mkdir -p proc/123 sys/fs/cgroup/user.slice
printf '123 (game) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 22222 0\n' > proc/123/stat
touch sys/fs/cgroup/user.slice/cgroup.procs
printf '123\t11111\t%s\t%s\n' "$CGROUP_V2_ROOT/user.slice" "$(stat -Lc '%d:%i' "$CGROUP_V2_ROOT/user.slice")" > run/.ccd_pid_origin
restore_pid_to_origin 123 || :
[[ ! -s sys/fs/cgroup/user.slice/cgroup.procs ]] && echo untouched
""", "untouched")
probe("H18 active session blocks removal", r"""
echo 60 > proc/sys/vm/swappiness
apply_game_settings --global run-a
rc=0; check_safe_removal || rc=$?
[[ "$rc" != 0 && -f run/.session && ! -e lock.removing ]] && echo retained
restore_game_settings run-a
check_safe_removal
[[ -f lock.removing ]] && echo removable
""", "retained\nremovable")
probe("G01 profile conflict and reverse close", r"""
echo VM_SWAPPINESS=21 > profiles/a.conf
echo VM_SWAPPINESS=22 > profiles/b.conf
echo 60 > proc/sys/vm/swappiness
apply_game_settings a run-a
rc=0; apply_game_settings b run-b || rc=$?
[[ "$rc" != 0 ]] && echo refused
apply_game_settings a run-c
echo "$(cat proc/sys/vm/swappiness) $(_refcount_read)"
restore_game_settings run-c
echo "$(cat proc/sys/vm/swappiness) $(_refcount_read)"
restore_game_settings run-a
echo "$(cat proc/sys/vm/swappiness) $(_refcount_read)"
""", "refused\n21 2\n21 1\n60 0")
probe("G11 disable all groups", r"""
for k in ${!TUNE_GROUP_@}; do printf -v "$k" '%s' 0; done
echo 60 > proc/sys/vm/swappiness
apply_game_settings --global run-a
echo "$(cat proc/sys/vm/swappiness)"
find run -maxdepth 1 -type f -name '_*' | wc -l
restore_game_settings run-a
""", "60\n0")
probe("H04 atomic VM pair journal", r"""
echo 'dirty_ratio 20 0' > run/.vm_dirty
echo 'dirty_background_ratio 10 0' >> run/.vm_dirty
mkdir proc/sys/vm/dirty_ratio
echo 0 > proc/sys/vm/dirty_bytes
echo 3 > proc/sys/vm/dirty_background_ratio
echo 0 > proc/sys/vm/dirty_background_bytes
restore_vm_dirty
cat run/.vm_dirty
rmdir proc/sys/vm/dirty_ratio
echo 5 > proc/sys/vm/dirty_ratio
restore_vm_dirty
[[ ! -f run/.vm_dirty ]] && printf '%s\n' "$(cat proc/sys/vm/dirty_ratio)" "$(cat proc/sys/vm/dirty_background_ratio)"
""", "dirty_ratio 20 0\n20\n10")
probe("H07 second partition rollback", r"""
CCD_ISOLATION_ENABLED=1
CCD_MONITOR_MODE=timed
CCD_MONITOR_SECONDS=0
detect_ccx_groups() { CCX_GROUPS=(0-3 4-7); }
mount() { echo "cgroup2 on $CGROUP_V2_ROOT type cgroup2"; }
echo cpuset > sys/fs/cgroup/cgroup.controllers
echo cpuset > sys/fs/cgroup/cgroup.subtree_control
mkdir -p sys/fs/cgroup/user.slice
echo 0-7 > sys/fs/cgroup/user.slice/cpuset.cpus
setup_cpuset_group() { [[ "$1" == theUgly ]] && return 0; return 2; }
move_root_level_procs() { echo '0 0'; }
move_launcher_tree_once() { echo '0 0 0'; }
apply_ccd_isolation || :
cat sys/fs/cgroup/user.slice/cpuset.cpus
[[ ! -f run/.ccd_cpuset_saved ]] && echo cleared
""", "0-7\ncleared")
print("Failed regressions:", findings)
sys.exit(int(bool(findings)))
