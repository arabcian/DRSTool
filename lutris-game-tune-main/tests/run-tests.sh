#!/usr/bin/env bash
# =============================================================================
# tests/run-tests.sh — dependency-free unit tests for lutris-game-tune.sh
#
# The script is SOURCED with GT_TEST_DIR set, which redirects STATE_DIR, config,
# profile dir and log into a temp dir and relaxes the "owned by root" checks to
# "owned by me". That hook only works for NON-root users, so when started as
# root this file re-executes itself as "nobody".
#
# Usage:  bash tests/run-tests.sh
# =============================================================================
# shellcheck disable=SC2034
set -euo pipefail

if (( EUID == 0 )); then
    if command -v setpriv >/dev/null 2>&1; then
        exec setpriv --reuid=65534 --regid=65534 --clear-groups bash "$0" "$@"
    fi
    echo "SKIP: running as root and setpriv not available" >&2
    exit 0
fi

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT
export GT_TEST_DIR="${TMP}"
mkdir -p "${TMP}/profiles"
chmod 755 "${TMP}/profiles"

# shellcheck source=../lutris-game-tune.sh
source "${HERE}/../lutris-game-tune.sh"
LOG_LEVEL=ERROR   # keep test output quiet

PASS=0; FAIL=0
t() {   # t "description" command...   (command must succeed)
    local desc="$1"; shift
    if "$@" >/dev/null 2>&1; then PASS=$((PASS + 1)); else FAIL=$((FAIL + 1)); echo "FAIL: ${desc}"; fi
}
eq() {  # eq "description" expected actual
    if [[ "$2" == "$3" ]]; then PASS=$((PASS + 1)); else FAIL=$((FAIL + 1)); echo "FAIL: $1 (expected '$2', got '$3')"; fi
}
no() {  # no "description" command...   (command must FAIL)
    local desc="$1"; shift
    if "$@" >/dev/null 2>&1; then FAIL=$((FAIL + 1)); echo "FAIL: ${desc} (unexpectedly succeeded)"; else PASS=$((PASS + 1)); fi
}
newconf() { printf '%s\n' "$@" > "${TMP}/c.conf"; chmod 644 "${TMP}/c.conf"; }

# --- cpulist --------------------------------------------------------------------
eq "cpulist 0-15"       16 "$(_cpulist_count "0-15")"
eq "cpulist ranges"     16 "$(_cpulist_count "0-7,16-23")"
eq "cpulist single"      1 "$(_cpulist_count "3")"
eq "cpulist mixed"      13 "$(_cpulist_count "0-5,12-17,20")"

# --- numeric/verify helpers --------------------------------------------------------
eq "to_num dec"   7 "$(_to_num 007)"
eq "to_num hex"   7 "$(_to_num 0x0007)"
eq "to_num text"  "" "$(_to_num performance)"
printf '0x0007\n' > "${TMP}/f1"
before=${STAT_APPLIED}; _verify_applied "${TMP}/f1" 7 hexcase >/dev/null 2>&1
eq "verify: hex readback counts as applied" $((before + 1)) "${STAT_APPLIED}"
printf 'always madvise [never]\n' > "${TMP}/f2"
before=${STAT_APPLIED}; _verify_applied "${TMP}/f2" never choice >/dev/null 2>&1
eq "verify: bracketed choice matches" $((before + 1)) "${STAT_APPLIED}"
printf '5\n' > "${TMP}/f3"
before=${STAT_MISMATCH}; _verify_applied "${TMP}/f3" 9 mism >/dev/null 2>&1
eq "verify: mismatch is counted" $((before + 1)) "${STAT_MISMATCH}"

# --- tune_param / restore_param round trip --------------------------------------------
mkdir -p "${STATE_DIR}"; chmod 700 "${STATE_DIR}"
printf '60\n' > "${TMP}/swap"
tune_param "${TMP}/swap" 10 swappiness >/dev/null 2>&1
eq "tune_param writes"          10 "$(cat "${TMP}/swap")"
tune_param "${TMP}/swap" 20 swappiness >/dev/null 2>&1
restore_param "${TMP}/swap" swappiness >/dev/null 2>&1
eq "restore keeps FIRST original" 60 "$(cat "${TMP}/swap")"
printf 'always [madvise] never\n' > "${TMP}/thp"
tune_choice_param "${TMP}/thp" never thp >/dev/null 2>&1
restore_param "${TMP}/thp" thp >/dev/null 2>&1
eq "choice param restores bracketed item" madvise "$(cat "${TMP}/thp")"
printf '100\n' > "${TMP}/mm"
tune_param_atleast "${TMP}/mm" 50 mm >/dev/null 2>&1
eq "atleast never lowers" 100 "$(cat "${TMP}/mm")"
tune_param_atleast "${TMP}/mm" 500 mm >/dev/null 2>&1
eq "atleast raises" 500 "$(cat "${TMP}/mm")"
restore_param "${TMP}/mm" mm >/dev/null 2>&1
eq "atleast restores" 100 "$(cat "${TMP}/mm")"
DRY_RUN=1; printf '1\n' > "${TMP}/dry"
tune_param "${TMP}/dry" 2 dry >/dev/null 2>&1
DRY_RUN=0
eq "dry-run writes nothing" 1 "$(cat "${TMP}/dry")"
no "dry-run saves nothing" test -e "$(_save_name "${TMP}/dry")"
: > "${STATE_DIR}/_proc_irq_999999_smp_affinity_list"
restore_irq_affinity >/dev/null 2>&1
no "restore drops the record of a vanished IRQ" test -e "${STATE_DIR}/_proc_irq_999999_smp_affinity_list"

# --- config parser ---------------------------------------------------------------------
newconf "VM_SWAPPINESS=33" "SET_IRQ_AFFINITY=1" 'IRQ_AFFINITY_CLASSES="gpu net"' "IRQ_AFFINITY_CPUS=8-15,24-31" "NVME_IO_SCHEDULER=bfq" "INTEL_MAX_PERF_PCT=90"
load_config_file "${TMP}/c.conf" >/dev/null 2>&1
eq "conf: int key"        33 "${VM_SWAPPINESS}"
eq "conf: bool key"        1 "${SET_IRQ_AFFINITY}"
eq "conf: quoted class list" "gpu net" "${IRQ_AFFINITY_CLASSES}"
eq "conf: cpulist with comma" "8-15,24-31" "${IRQ_AFFINITY_CPUS}"
eq "conf: scheduler"     bfq "${NVME_IO_SCHEDULER}"
eq "conf: intel pct"      90 "${INTEL_MAX_PERF_PCT}"
newconf 'CCD_PROTECTED_PROCS="steam|Xwayland"'
load_config_file "${TMP}/c.conf" >/dev/null 2>&1
eq "conf: quoted process list" "steam|Xwayland" "${CCD_PROTECTED_PROCS}"
newconf "VM_SWAPPINESS=500" "NVME_IO_SCHEDULER=cfq" "IRQ_AFFINITY_CPUS=8;rm" "IRQ_AFFINITY_CLASSES=gpu;x" "VM_DIRTY_BYTES=5" "VM_MAX_MAP_COUNT=99999999999" "AMDGPU_PERF_LEVEL=evil"
load_config_file "${TMP}/c.conf" >/dev/null 2>&1
eq "conf: out-of-range rejected"  33 "${VM_SWAPPINESS}"
eq "conf: bad scheduler rejected" bfq "${NVME_IO_SCHEDULER}"
eq "conf: bad cpulist rejected"   "8-15,24-31" "${IRQ_AFFINITY_CPUS}"
eq "conf: bad class list rejected" "gpu net" "${IRQ_AFFINITY_CLASSES}"
eq "conf: dirty bytes lower bound" 268435456 "${VM_DIRTY_BYTES}"
eq "conf: max_map_count upper bound" 2147483642 "${VM_MAX_MAP_COUNT}"
eq "conf: amdgpu level whitelist" high "${AMDGPU_PERF_LEVEL}"
newconf "SET_SCX_SCHED=1" "SCX_SCHEDULER=scx_bpfland"
load_config_file "${TMP}/c.conf" >/dev/null 2>&1
eq "conf: scx enabled"           1 "${SET_SCX_SCHED}"
eq "conf: scx scheduler"  scx_bpfland "${SCX_SCHEDULER}"
SET_SCX_SCHED=0; SCX_SCHEDULER="scx_lavd"
newconf "SET_SCX_SCHED=yes" "SCX_SCHEDULER=scx_evil;rm"
load_config_file "${TMP}/c.conf" >/dev/null 2>&1
eq "conf: scx flag whitelist"    0 "${SET_SCX_SCHED}"
eq "conf: scx name whitelist" scx_lavd "${SCX_SCHEDULER}"
restore_scx_sched >/dev/null 2>&1
eq "scx: restore without pid is a no-op" 0 $?
newconf "VM_SWAPPINESS=44 # trailing comment"
load_config_file "${TMP}/c.conf" >/dev/null 2>&1
eq "conf: trailing comment line is rejected as a whole" 33 "${VM_SWAPPINESS}"
chmod 666 "${TMP}/c.conf"; newconf "VM_SWAPPINESS=11"; chmod 666 "${TMP}/c.conf"
rc=0; load_config_file "${TMP}/c.conf" >/dev/null 2>&1 || rc=$?
eq "conf: group/other-writable file refused (rc 3)" 3 "${rc}"
eq "conf: ...and not applied" 33 "${VM_SWAPPINESS}"
ln -sf "${TMP}/c.conf" "${TMP}/link.conf"
rc=0; load_config_file "${TMP}/link.conf" >/dev/null 2>&1 || rc=$?
eq "conf: symlink refused (rc 3)" 3 "${rc}"

# --- profiles ----------------------------------------------------------------------------
t  "profile name ok"            valid_profile_name "witcher3"
t  "profile name with dots"     valid_profile_name "a.b-c_d"
no "profile: path traversal"    valid_profile_name "../etc/passwd"
no "profile: slash"             valid_profile_name "a/b"
no "profile: leading dot"       valid_profile_name ".hidden"
no "profile: empty"             valid_profile_name ""
no "profile: too long"          valid_profile_name "$(printf 'a%.0s' {1..65})"
printf 'VM_SWAPPINESS=7\n' > "${TMP}/profiles/g1.conf"; chmod 644 "${TMP}/profiles/g1.conf"
t  "profile loads"              load_profile g1
eq "profile overrides"          7 "${VM_SWAPPINESS}"
no "missing profile fails"      load_profile nope
chmod 666 "${TMP}/profiles/g1.conf"
no "writable profile refused"   load_profile g1
chmod 644 "${TMP}/profiles/g1.conf"; chmod 777 "${TMP}/profiles"
no "writable profile dir refused" load_profile g1
chmod 755 "${TMP}/profiles"

# --- game entries / stale detection ------------------------------------------------------
CCD_LAUNCHER=bash   # make _find_anchor() find this very test shell's ancestry
start_me="$(_pid_start "$$")"
t  "pid start is numeric" test -n "${start_me}"
eq "inc: first game"  1 "$(refcount_inc one first)"
eq "inc: second game" 2 "$(refcount_inc two second)"
eq "mirror file"      2 "$(cat "${REFCOUNT_FILE}")"
eq "duplicate PRE is idempotent" 2 "$(refcount_inc one first)"
eq "unknown POST cannot remove either session" 2 "$(refcount_dec unknown)"
eq "dec: one left"    1 "$(refcount_dec first)"
eq "duplicate POST cannot remove second session" 1 "$(refcount_dec first)"
eq "dec: none left"   0 "$(refcount_dec second)"
no "mirror removed at 0" test -e "${REFCOUNT_FILE}"
eq "dec below zero is safe" 0 "$(refcount_dec)"

# stale: anchor process that is dead / reused
sleep 0 & dead=$!; wait "${dead}" 2>/dev/null || true
mkdir -p "${GAMES_DIR}"
printf '%s %s dead\n' "${dead}" 12345 > "${GAMES_DIR}/1-dead"
printf '%s %s alive\n' "$$" "${start_me}" > "${GAMES_DIR}/2-alive"
printf '0 0 anchorless\n' > "${GAMES_DIR}/3-anchorless"
touch -d '2 minutes ago' "${GAMES_DIR}"/*
sweep_stale_games >/dev/null 2>&1
no "stale entry (dead launcher) dropped"  test -e "${GAMES_DIR}/1-dead"
t  "live entry kept"                      test -e "${GAMES_DIR}/2-alive"
t  "anchorless entry kept"                test -e "${GAMES_DIR}/3-anchorless"
eq "count after sweep" 2 "$(_refcount_read)"
# young entries are never swept
printf '%s %s young\n' "${dead}" 12345 > "${GAMES_DIR}/4-young"
sweep_stale_games >/dev/null 2>&1
t  "entry younger than STALE_MIN_AGE kept" test -e "${GAMES_DIR}/4-young"
# POST prefers an entry of a dead launcher over a live one
rm -f "${GAMES_DIR}/4-young"; touch -d '2 minutes ago' "${GAMES_DIR}"/*
printf '%s %s dead2\n' "${dead}" 12345 > "${GAMES_DIR}/0-dead2"; touch -d '2 minutes ago' "${GAMES_DIR}/0-dead2"
refcount_dec >/dev/null 2>&1 || true
t "unmatched POST does not remove a stale entry" test -e "${GAMES_DIR}/0-dead2"
t  "dec keeps the live entry"                    test -e "${GAMES_DIR}/2-alive"
# same-launcher match: an entry anchored to POST's own launcher goes first
rm -rf "${GAMES_DIR}"; mkdir -p "${GAMES_DIR}"
read -r ma ms <<< "$(_find_anchor "${PPID}")"
if (( ma > 0 )); then
    printf '0 0 other\n'      > "${GAMES_DIR}/1-other"
    printf '%s %s mine\n' "${ma}" "${ms}" > "${GAMES_DIR}/2-mine"
    refcount_dec >/dev/null 2>&1 || true
    no "dec removes the same-launcher entry" test -e "${GAMES_DIR}/2-mine"
    t  "dec leaves the other launcher's entry" test -e "${GAMES_DIR}/1-other"
fi
rm -rf "${GAMES_DIR}"; rm -f "${REFCOUNT_FILE}"
# legacy counter file migrates
printf '2' > "${REFCOUNT_FILE}"
eq "legacy counter migrated + 1" 3 "$(refcount_inc)"
rm -rf "${GAMES_DIR}"; rm -f "${REFCOUNT_FILE}"

# --- IRQ class mapping ----------------------------------------------------------------------
IRQ_AFFINITY_CLASSES="gpu nvme net usb"
t  "irq: gpu class"   _irq_class_wanted 0x030000
t  "irq: nvme class"  _irq_class_wanted 0x010802
t  "irq: net class"   _irq_class_wanted 0x020000
t  "irq: usb class"   _irq_class_wanted 0x0c0330
no "irq: audio not selected"  _irq_class_wanted 0x040300
no "irq: storage sata ignored" _irq_class_wanted 0x010601
IRQ_AFFINITY_CLASSES="audio"
t  "irq: audio when selected" _irq_class_wanted 0x040300

# --- vendor ----------------------------------------------------------------------------------
detect_cpu_vendor >/dev/null 2>&1
t  "vendor detected" test "${CPU_VENDOR}" = intel -o "${CPU_VENDOR}" = amd -o "${CPU_VENDOR}" = unknown

# --- safe crashed-launcher recovery: NEVER override a live or unanchored game ---
rm -rf "${STATE_DIR}"; mkdir -p "${GAMES_DIR}"
printf 'fake active state\n' > "${STATE_DIR}/.summary"
# Subshell stubs _restore_all so the test never touches the host tuning.
(
    _restore_all() { printf 'restored\n' > "${TMP}/recovered"; }
    printf '0 0 legacy\n' > "${GAMES_DIR}/legacy"
    rc=0; recover_stale_session >/dev/null 2>&1 || rc=$?
    [[ "${rc}" == 2 && ! -f "${TMP}/recovered" ]]
) && PASS=$((PASS + 1)) || { echo 'FAIL: unanchored game safety'; FAIL=$((FAIL + 1)); }
rm -f "${GAMES_DIR}/legacy"
(
    _restore_all() { printf 'restored\n' > "${TMP}/recovered"; }
    printf '%s %s still-running\n' "$$" "${start_me}" > "${GAMES_DIR}/live"
    touch -d '2 minutes ago' "${GAMES_DIR}/live"
    rc=0; recover_stale_session >/dev/null 2>&1 || rc=$?
    [[ "${rc}" == 0 && ! -f "${TMP}/recovered" ]]
) && PASS=$((PASS + 1)) || { echo 'FAIL: live launcher recovery safety'; FAIL=$((FAIL + 1)); }
rm -f "${GAMES_DIR}/live"
(
    _restore_all() { printf 'restored\n' > "${TMP}/recovered"; }
    printf '99999999 11 game\n' > "${GAMES_DIR}/stale"
    touch -d '2 minutes ago' "${GAMES_DIR}/stale"
    recover_stale_session >/dev/null 2>&1
    [[ -f "${TMP}/recovered" ]]
) && PASS=$((PASS + 1)) || { echo 'FAIL: stale launcher recovery'; FAIL=$((FAIL + 1)); }
rm -f "${TMP}/recovered"
rm -rf "${STATE_DIR}"

# --- session watcher moves ITSELF (not the PRE shell) into theUgly ---------------
(
    ensure_state_dir
    mkdir -p "${TMP}/good" "${TMP}/ugly"
    : > "${TMP}/ugly/cgroup.procs"
    CCD_MONITOR_INTERVAL=1
    start_session_monitor "${TMP}/good" "${TMP}/ugly" >/dev/null 2>&1
    read -r mon mon_start < "${STATE_DIR}/${MONITOR_PID_FILE_NAME}" || [[ -n "${mon_start}" ]]
    for _ in 1 2 3 4 5 6 7 8 9 10; do [[ -s "${TMP}/ugly/cgroup.procs" ]] && break; sleep 0.1; done
    got="$(cat "${TMP}/ugly/cgroup.procs")"
    stop_session_monitor >/dev/null 2>&1
    [[ "${got}" == "${mon}" && "${got}" != "$$" && "${mon_start}" =~ ^[0-9]+$ ]]
) && PASS=$((PASS + 1)) || { echo 'FAIL: session watcher moves its own pid'; FAIL=$((FAIL + 1)); }
rm -rf "${STATE_DIR}" "${TMP}/good" "${TMP}/ugly"

# --- cgroup trees with literal glob characters in excluded names ---
cg="${TMP}/cg"
skip="${cg}/skip[1]*?"
mkdir -p "${skip}/children" "${cg}/skip1here"
printf '11\n' > "${skip}/children/cgroup.procs"
printf '22\n' > "${cg}/skip1here/cgroup.procs"
eq "excluded cgroup subtree is skipped literally" 22 "$(collect_all_pids_under "${cg}" "${skip}")"
eq "root below excluded cgroup is skipped" "" "$(collect_all_pids_under "${skip}/children" "${skip}")"

# --- restore failures retain the only saved original value ---
ensure_state_dir
printf '42' > "${TMP}/restore-original"
tune_param "${TMP}/restore-original" 17 test-restore >/dev/null 2>&1
rm -f "${TMP}/restore-original"
restore_param "${TMP}/restore-original" test-restore >/dev/null 2>&1
t "missing restore target retains original" test -f "$(_save_name "${TMP}/restore-original")"
printf '17' > "${TMP}/restore-original"
restore_param "${TMP}/restore-original" test-restore >/dev/null 2>&1
eq "restored original after target returns" 42 "$(cat "${TMP}/restore-original")"
no "successful retry clears snapshot" test -f "$(_save_name "${TMP}/restore-original")"
rm -rf "${STATE_DIR}"
# Supervised sessions are intentionally not inferred from launcher PID.
ensure_state_dir
refcount_inc "" run-aaaaaaaa >/dev/null
refcount_inc "" run-bbbbbbbb >/dev/null
eq "supervised sessions distinct" 2 "$(_refcount_read)"
eq "supervised session stays unanchored" '0 0 none' "$(cat "${GAMES_DIR}/session-run-aaaaaaaa")"
eq "supervised POST matches own token" 1 "$(refcount_dec run-aaaaaaaa)"
eq "late duplicate POST leaves other game" 1 "$(refcount_dec run-aaaaaaaa)"
rm -rf "${STATE_DIR}"

echo
echo "passed: ${PASS}   failed: ${FAIL}"
(( FAIL == 0 ))
