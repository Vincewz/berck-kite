"""Régressions hors réseau du workflow de détection YOLO."""
import json
import os
import runpy
import sys
from datetime import timedelta
from unittest.mock import mock_open, patch

import requests

from test_weather_fallback import NOW, SCRIPTS, OfflineTestCase, conditions


class ConditionsGateTests(OfflineTestCase):
    def run_gate(self, now=NOW, expect_weather=True, **mock_kwargs):
        output_file = mock_open()
        with (
            patch.dict(sys.modules, {"kite_conditions": conditions}),
            patch.object(conditions, "now_paris", return_value=now),
            patch.object(conditions, "current_conditions", **mock_kwargs) as current,
            patch.dict(os.environ, {"GITHUB_OUTPUT": "/unused/mock-output"}),
            patch("builtins.open", output_file),
        ):
            try:
                runpy.run_path(str(SCRIPTS / "check_conditions.py"), run_name="__main__")
            except SystemExit as exc:
                code = exc.code
            else:
                code = 0
        if expect_weather:
            current.assert_called_once_with(now)
        else:
            current.assert_not_called()
        writes = "".join(call.args[0] for call in output_file().write.call_args_list)
        return code, writes

    def test_unavailable_weather_exits_one(self):
        code, writes = self.run_gate(side_effect=requests.Timeout("deux sources KO"))
        self.assertEqual(code, 1)
        self.assertIn("conditions_ok=false\n", writes)
        self.assertIn("reason=API meteo indisponible\n", writes)
        self.assertIn("::error::", self.stdout.getvalue())

    def test_unfavorable_weather_exits_zero(self):
        code, writes = self.run_gate(return_value={
            "ok": False,
            "reason": "vent insuffisant",
            "wind_kt": 2.0,
            "wind_dir": 270,
            "temp_c": 10,
            "rain_mm": 0,
            "sunrise": NOW.replace(hour=8),
            "sunset": NOW.replace(hour=17),
        })
        self.assertEqual(code, 0)
        self.assertIn("conditions_ok=false\n", writes)
        self.assertIn("reason=vent insuffisant\n", writes)
        self.assertNotIn("::error::", self.stdout.getvalue())

    def test_night_skips_weather_in_winter_and_summer(self):
        for now in (NOW.replace(hour=0), NOW.replace(month=6, hour=2)):
            with self.subTest(now=now):
                code, writes = self.run_gate(now=now, expect_weather=False)
                self.assertEqual(code, 0)
                self.assertIn("reason=hors lumiere", writes)
                self.assertNotIn("weather_snapshot=", writes)

    def test_festival_skips_weather_in_daylight(self):
        code, writes = self.run_gate(now=NOW.replace(month=4, day=20), expect_weather=False)
        self.assertEqual(code, 0)
        self.assertIn("reason=festival", writes)

    def test_favorable_weather_is_passed_to_inference(self):
        code, writes = self.run_gate(return_value=conditions.conditions_from_payload(PAYLOAD, NOW))
        self.assertEqual(code, 0)
        outputs = dict(line.split("=", 1) for line in writes.splitlines())
        self.assertEqual(outputs["conditions_ok"], "true")
        with patch.object(conditions, "current_weather_payload") as fetch:
            result = conditions.conditions_for_inference(NOW + timedelta(minutes=5), outputs["weather_snapshot"])
        fetch.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertEqual(result["wind_dir"], 270)


PAYLOAD = {
    "current": {"wind_speed_10m": 30, "wind_direction_10m": 270, "temperature_2m": 10, "precipitation": 0},
    "daily": {"sunrise": ["2026-11-17T08:00"], "sunset": ["2026-11-17T17:00"]},
}


class WeatherSnapshotTests(OfflineTestCase):
    def test_expired_or_missing_snapshot_refreshes_weather(self):
        snapshot = json.dumps({"checked_at": NOW.isoformat(), "payload": PAYLOAD})
        for value in (None, snapshot):
            with self.subTest(value=value), patch.object(conditions, "current_weather_payload", return_value=PAYLOAD) as fetch:
                self.assertTrue(conditions.conditions_for_inference(NOW + timedelta(minutes=21), value)["ok"])
                fetch.assert_called_once()

    def test_fresh_snapshot_rechecks_light_at_inference_time(self):
        just_before_limit = NOW.replace(hour=17, minute=29)
        snapshot = json.dumps({"checked_at": just_before_limit.isoformat(), "payload": PAYLOAD})
        result = conditions.conditions_for_inference(just_before_limit + timedelta(minutes=2), snapshot)
        self.assertFalse(result["ok"])
        self.assertIn("hors lumiere", result["reason"])
