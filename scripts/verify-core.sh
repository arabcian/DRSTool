#!/usr/bin/env bash
# Runs on any Python>=3.12 installation with PyYAML and ruamel.yaml.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
python -m compileall -q drstool_core drstool_gui tests
python -m unittest discover -s tests -p test_audit_regressions.py -v
python -m unittest discover -s tests -p test_core.py -v
python -m unittest discover -s tests -p test_bug_audit.py -v
python -m unittest discover -s tests -p test_crash_triage.py -v
python -m unittest discover -s tests -p test_bisect_search.py -v
python -m unittest discover -s tests -p test_xid_analysis.py -v
python -m unittest discover -s tests -p test_new_features.py -v
python -m unittest discover -s tests -p test_integration_plan.py -v
python -m unittest discover -s tests -p test_perf_regressions.py -v
python -m unittest discover -s tests -p test_launch_advisors.py -v
python -m unittest discover -s tests -p test_incident_recovery.py -v
python -m unittest discover -s tests -p test_maintenance.py -v
python -m unittest discover -s tests -p test_feature_ideas.py -v
python -m unittest discover -s tests -p test_review_fixes.py -v
python -m unittest discover -s tests -p test_quality_of_life.py -v
python -m unittest discover -s tests -p test_driver_modernize.py -v
python -m unittest discover -s tests -p test_bottleneck.py -v
python -m unittest discover -s tests -p test_gpu_telemetry.py -v
python -m unittest discover -s tests -p test_display_info.py -v
python -m unittest discover -s tests -p test_recipes.py -v
python -m unittest discover -s tests -p test_optiscaler.py -v
python -m unittest discover -s tests -p test_optiscaler_files.py -v
python -m unittest discover -s tests -p test_catalog_package.py -v   # needs ssh-keygen; skips otherwise
python -m unittest discover -s tests -p test_properties_core.py -v   # needs hypothesis; skips otherwise
python -m unittest discover -s tests -p test_lutris_config.py -v
python -m unittest discover -s tests -p test_profile_store.py -v
python -m unittest discover -s tests -p test_release.py -v
python -m unittest discover -s tests -p test_live_process.py -v
python -m unittest discover -s tests -p test_launch_check.py -v
python -m unittest discover -s tests -p test_launch_guard.py -v
python -m unittest discover -s tests -p test_setting_effect.py -v
python -m unittest discover -s tests -p test_runner_migration.py -v
python -m unittest discover -s tests -p test_run_target.py -v
python -m unittest discover -s tests -p test_update_check.py -v
python -m unittest discover -s tests -p test_change_feed.py -v
python -m unittest discover -s tests -p test_full_backup.py -v
python -m unittest discover -s tests -p test_appimage.py -v
bash lutris-game-tune-main/tests/run-tests.sh
bash lutris-game-tune-main/tests/wrapper-tests.sh   # needs root; skips otherwise
gcc -Wall -Wextra -Werror -fsyntax-only lutris-game-tune-main/lutris-game-tune-wrapper.c
