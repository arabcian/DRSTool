"""GPU telemetry with a stand-in NVML library built from C, so the real calling convention is used."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drstool_core import game_report, gpu_telemetry as gt, storage_budget  # noqa: E402
from drstool_core.game_links import LinkStore  # noqa: E402
from drstool_core.session_recorder import SessionStore, supervise  # noqa: E402

FAKE = r"""
#include <string.h>
typedef struct { unsigned long long total, free, used; } mem;
typedef struct { unsigned gpu, memory; } util;
typedef struct { char legacy[16]; unsigned domain, bus, device, id, sub; char bus_id[32]; } pci;
typedef struct { unsigned version, sensor; int temperature; } temp1;
static int cards[2] = {0, 1};
int nvmlInit_v2(void) { return INIT; }
int nvmlShutdown(void) { return 0; }
int nvmlDeviceGetCount_v2(unsigned *n) { *n = 2; return 0; }
int nvmlDeviceGetHandleByIndex_v2(unsigned i, void **d) { if (i > 1) return 2; *d = &cards[i]; return 0; }
int nvmlDeviceGetName(void *d, char *s, unsigned n) { strncpy(s, *(int *)d ? "Card B" : "Card A", n); return 0; }
int nvmlDeviceGetPciInfo_v3(void *d, pci *p) { p->domain = 0; p->bus = *(int *)d ? 0x41 : 1; p->device = 0; return 0; }
int nvmlDeviceGetMemoryInfo(void *d, mem *m) { m->total = 16ull << 30; m->used = 5ull << 30; m->free = 11ull << 30; return 0; }
int nvmlDeviceGetUtilizationRates(void *d, util *u) { u->gpu = 97; u->memory = 40; return 0; }
int nvmlDeviceGetClockInfo(void *d, unsigned type, unsigned *mhz) { *mhz = type ? 11200 : 2505; return 0; }
#ifdef OLD
int nvmlDeviceGetTemperature(void *d, unsigned sensor, unsigned *t) { *t = 70 + *(int *)d; return 0; }
int nvmlDeviceGetCurrentClocksThrottleReasons(void *d, unsigned long long *r) { *r = 0x24; return 0; }
#else
int nvmlDeviceGetTemperatureV(void *d, temp1 *t) { if (t->version != (sizeof(temp1) | 1u << 24)) return 25; t->temperature = 70 + *(int *)d; return 0; }
int nvmlDeviceGetCurrentClocksEventReasons(void *d, unsigned long long *r) { *r = 0x800004; return 0; }
int nvmlDeviceGetPowerUsage(void *d, unsigned *mw) { if (*(int *)d) return 3; *mw = 301500; return 0; }
#endif
"""


@unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
class FakeLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        source = Path(cls._tmp.name) / "nvml.c"
        source.write_text(FAKE)
        cls.dirs = {}
        for name, flags in (("new", ["-DINIT=0"]), ("old", ["-DINIT=0", "-DOLD"]), ("broken", ["-DINIT=9"])):
            folder = Path(cls._tmp.name) / name
            folder.mkdir()
            subprocess.run(["cc", "-shared", "-fPIC", "-w", *flags, "-o", str(folder / gt.LIBRARY), str(source)], check=True)
            cls.dirs[name] = str(folder)

    def record(self, library, command=("sleep", "0.6")):
        """A recorded session with telemetry -> (store, session, telemetry summary, exit code)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = SessionStore(Path(tmp.name) / "sessions")
        session = store.begin(profile="P", profile_fp="f", command=list(command), env={}, game_key="steam:1")
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": self.dirs.get(library, "/nonexistent")}):
            recorder = gt.Recorder(gt.telemetry_path(store.directory, session["id"]), interval=0.1).start()
        rc, session = supervise(store, session, list(command), dict(os.environ))
        session["telemetry"] = recorder.stop()
        store.write(session)
        return store, session, session["telemetry"], rc

    def test_two_cards_and_an_unsupported_reading(self):
        store, session, data, rc = self.record("new")
        self.assertEqual((rc, data["status"]), (0, "ok"))
        a, b = data["gpus"]
        self.assertEqual((a["name"], a["temp_max_c"], a["power_max_w"], a["gpu_clock_median_mhz"], a["vram_max_mib"]),
                         ("Card A", 70, 301.5, 2505, 5120))
        self.assertEqual((b["name"], b["temp_max_c"]), ("Card B", 71))
        self.assertNotIn("power_max_w", b)
        self.assertGreaterEqual(a["samples"], 3)
        self.assertEqual(gt.slowed_share(a), {"power-limit": 1.0})
        path = gt.telemetry_path(store.directory, session["id"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(store.read(session["id"])["telemetry"]["gpus"], data["gpus"])

    def test_old_driver_names(self):
        data = self.record("old")[2]
        self.assertEqual(data["gpus"][0]["temp_max_c"], 70)
        self.assertEqual(set(data["gpus"][0]["reasons"]), {"power-limit", "sw-thermal"})
        self.assertNotIn("power_max_w", data["gpus"][0])

    def test_missing_or_failing_library_does_not_touch_the_game(self):
        for name in ("broken", "missing"):
            with self.subTest(name):
                store, session, data, rc = self.record(name, ("sh", "-c", "sleep 0.3; exit 7"))
                self.assertEqual((rc, session["exit_code"]), (7, 7))
                self.assertEqual(data["status"], "unavailable")
                self.assertTrue(data["reason"])
                self.assertEqual(session["status"], "nonzero_exit")

    def test_budget_and_report(self):
        store, session, _data, _rc = self.record("new")
        links = LinkStore(store.directory / "links.json")
        items = storage_budget.budget(sessions=store, dll_root=store.directory / "none",
                                      offline_root=store.directory / "none")["games"][0]["categories"]["session_folders"]
        self.assertEqual([i["path"] for i in items["items"]], [str(gt.telemetry_path(store.directory, session["id"]))])
        for include in (False, True):
            out = store.directory / f"report-{include}.zip"
            game_report.export_game("steam:1", output=out, session_store=store, link_store=links, system_info={},
                                    include_telemetry=include)
            with zipfile.ZipFile(out) as z:
                self.assertEqual("gpu_telemetry.csv" in z.namelist(), include)
                summary = json.loads(z.read("report.json"))["sessions"][0]["telemetry"]
            self.assertEqual(summary["gpus"][0]["temp_max_c"], 70)
            self.assertNotIn("file", summary)

    def test_sampler_ends_with_its_parent(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "t.csv"
            env = {**os.environ, "LD_LIBRARY_PATH": self.dirs["new"]}
            # 1 is never the parent here: the first check after a sample must end the loop.
            done = subprocess.run([sys.executable, "-I", gt.__file__, str(out), "0.05", "1"], env=env, timeout=10)
            self.assertEqual(done.returncode, 0)
            self.assertEqual(len(gt.read(out)), 2)


class ReadingTests(unittest.TestCase):
    def rows(self, start, count, pci="0000:01:00", gpu=0):
        return [{"time": start + i, "gpu": gpu, "pci": pci, "name": "x", "temp_c": 60.0 + i, "power_w": None,
                 "gpu_clock_mhz": 2000.0, "mem_clock_mhz": None, "gpu_load": 50.0, "vram_used_mib": 1.0,
                 "vram_total_mib": 2.0, "reasons": ["idle"]} for i in range(count)]

    def test_window_around_an_event_prefers_its_card(self):
        rows = self.rows(1000, 120) + self.rows(1000, 120, "0000:41:00", 1)
        near = gt.around(rows, 1060, 30, "0000:01:00")
        self.assertEqual((len(near), {r["gpu"] for r in near}), (61, {0}))
        self.assertEqual({r["gpu"] for r in gt.around(rows, 1060, 30, "41:00.0")}, {1})
        self.assertEqual({r["gpu"] for r in gt.around(rows, 1060, 30)}, {0, 1})

    def test_xid_event_gets_samples(self):
        with tempfile.TemporaryDirectory() as td:
            session = {"id": "a" * 32, "telemetry": {"status": "ok"}}
            now = time.time()
            text = ",".join(gt.COLUMNS) + "\n" + "".join(
                f"{now + i},0,0000:01:00,x,{60 + i},300,2500,1,99,1,2,0x40\n" for i in range(5)) + f"{now + 9},0,00"
            gt.telemetry_path(Path(td), session["id"]).write_text(text)
            report = {"events": [{"category": "xid", "timestamp": now, "pci_device": "0000:01:00"},
                                 {"category": "oom", "timestamp": now}]}
            xid, oom = gt.attach_to_events(report, Path(td), session)["events"]
            self.assertEqual([s["temp_c"] for s in xid["telemetry"]], [60, 61, 62, 63, 64])
            self.assertEqual(xid["telemetry"][0]["reasons"], ["hw-thermal"])
            self.assertNotIn("telemetry", oom)

    def test_idle_is_not_a_slowdown(self):
        self.assertEqual(gt.slowed_share(gt.summarise(self.rows(0, 5))[0]), {})


if __name__ == "__main__":
    unittest.main()
