#!/usr/bin/env bash
# Runs every test. Needs: node, python3, playwright (pip install playwright && playwright install chromium),
# and a built dist/ (python build.py, and python build.py --local, from the repo root).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p shots
python3 gen_gcode.py bambu bambu.gcode
python3 gen_gcode.py marlin marlin.gcode
python3 gen_flags.py
node gen_big.js
node gen_orca_timing.js
node gen_bead.js
echo "== core";        node unit.js; node core_test.js; node flags_test.js; node timing_test.js; node bead_test.js; node parse_precision_test.js; node change_core_test.js; node live_core_test.js; node live_speed_test.js; node live_track_test.js; node coast_core_test.js; node debug_core_test.js; node fixed_view_test.js; node shadow_test.js; node cluster_test.js; node nav_test.js; node mesh_test.js; node time_model_test.js; node learn_fix_test.js; node cam_view_test.js; node time_model_modes_test.js; node background_replay_test.js; node x2d_timing_test.js; node dual_nozzle_test.js
echo "== page";        python3 ui_test.py; python3 code_test.py; python3 center_test.py; python3 flags_ui.py; python3 speed_test.py; python3 blur_test.py; python3 bead_ui.py; python3 tube_page_test.py; python3 depth_page_test.py; python3 far_page_test.py; python3 aa_page_test.py; python3 change_page_test.py; python3 debug_page_test.py; python3 coast_page_test.py; python3 controls_test.py; python3 nav_page_test.py; python3 away_page_test.py; python3 report_page_test.py; python3 learn_page_test.py; python3 past_page_test.py; python3 view_page_test.py; python3 top_bar_page_test.py; python3 cam_view_page_test.py; python3 view_buttons_page_test.py; python3 printers_page_test.py; python3 camera_video_page_test.py; python3 background_learn_page_test.py; python3 playstop_page_test.py; python3 hud_width_page_test.py; python3 support_page_test.py; python3 shell_pieces_page_test.py; python3 stack_test.py; python3 export_test.py; python3 export_host_test.py; python3 export_orca_env_test.py
echo "== plugin";      python3 plugin_harness.py; python3 harness2.py; python3 plugin_export_test.py; python3 plugin_export_e2e.py; python3 live_feed_test.py; python3 live_debug_feed_test.py; python3 variant_test.py; python3 live_diag_test.py; python3 live_capture_test.py; python3 live_camera_test.py; python3 rtsp_camera_test.py; python3 two_printers_test.py; python3 untied_send_test.py; python3 keep_sent_test.py; python3 camera_hub_test.py; python3 chamber_temp_test.py; python3 fan_labels_test.py; python3 nozzles_test.py; python3 background_record_test.py; python3 deploy_test.py; python3 printer_card_layout_test.py; python3 hud_layout_test.py; python3 model_mesh_test.py; python3 plate_pick_test.py; python3 multi_plate_test.py; python3 import_test.py; python3 send_plate_test.py; python3 plate_file_test.py; python3 away_test.py; python3 model_page_test.py; python3 sent_page_test.py; python3 prefs_test.py; python3 permissions_declare_test.py; python3 build_number_test.py
