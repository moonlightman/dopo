import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from wisland.services import audio
from wisland.ui.pages.system import ControlsPage


class BrightnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.svc = audio.BrightnessService()
        self.addCleanup(self.svc.stop)

    def test_ddc_targets_zero_handle_after_enumeration_order_changes(self):
        first = (r"\\.\DISPLAY1", 0, 0, "A")
        second = (r"\\.\DISPLAY2", 0, 1, "B")
        with patch.object(audio, "_enum_physical", side_effect=[([second, first], []), ([first, second], [])]), \
                patch.object(audio, "_monitor_id", side_effect=lambda dev, idx: "id-" + dev[-1]), \
                patch.object(audio, "_ddc_get", side_effect=lambda h: 40 + h), \
                patch.object(audio, "_ddc_set", return_value=True) as write:
            self.svc._on_read(self.svc._read_all())
            self.assertEqual([(m["id"], m["num"]) for m in self.svc.monitors], [("id-1", 1), ("id-2", 2)])
            self.svc._apply({"id-1": 43}, self.svc.monitors)
            write.assert_called_once_with(0, 43)

    def test_wmi_matches_instance_and_excludes_unsupported_monitor(self):
        phys = [("display1", 0, None, ""), ("display2", 0, None, "")]
        with patch.object(audio, "_enum_physical", return_value=(phys, [])), \
                patch.object(audio, "_monitor_id", side_effect=lambda dev, _: dev), \
                patch.object(self.svc._wmi, "read", return_value=[("DISPLAY2_0", 62)]):
            self.svc._on_read(self.svc._read_all())
        self.svc.set("display1", 30)
        self.assertFalse(self.svc._pending)
        self.svc.set(None, 58)
        self.svc.set("display2", 53)
        self.assertEqual([m["brightness"] for m in self.svc.monitors], [None, 53])
        with patch.object(self.svc._wmi, "set") as write:
            self.svc._apply({"display2": 53}, self.svc.monitors)
            write.assert_called_once_with(53, "DISPLAY2_0")

    def test_wmi_powershell_fallback_scopes_target(self):
        with patch.object(self.svc._wmi, "_conn", return_value=None), \
                patch.object(audio, "run_hidden", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertTrue(self.svc._wmi.set(61, "DISPLAY2_0"))
            self.assertEqual(run.call_args.kwargs["env"]["WISLAND_WMI_INSTANCE"], "DISPLAY2_0")
            self.assertIn("$_.InstanceName -eq $env:WISLAND_WMI_INSTANCE", run.call_args.args[0][-1])

    def test_ui_independent_sliders_and_hot_unplug(self):
        ctx = Mock()
        ctx.mihome.visible.return_value = []
        ctx.mihome.state = []
        page = ControlsPage(ctx)
        page.resize(616, 480)
        page.show()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        a = dict(id="panel-a", name="A", num=1, brightness=30)
        b = dict(id="panel-b", name="B", num=2, brightness=70)
        page.set_brightness([a])
        self.assertTrue(page.screen_button.isHidden())
        page.set_brightness([a,b])
        self.assertAlmostEqual(page.bri.value, .5)
        QTest.mouseClick(page.screen_button, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertTrue(page.screen_panel.isVisible())
        for m in (a,b):
            _, label, slider = page.screen_rows[m["id"]]
            self.assertEqual(label.text(), f"显示器 {m['num']}")
            self.assertEqual(slider.value, m["brightness"] / 100)
            QTest.mouseClick(slider, QtCore.Qt.MouseButton.LeftButton, pos=slider.rect().center())
            target, value = ctx.brightness.set.call_args.args
            self.assertEqual(target, m["id"])
            self.assertAlmostEqual(value, 50, delta=1)
        page.set_brightness([a,dict(b, brightness=None)])
        self.assertFalse(page.screen_rows["panel-b"][2].isEnabled())
        page.set_brightness([b])
        self.assertTrue(page.screen_button.isHidden())
        self.assertTrue(page.screen_panel.isHidden())
        self.assertFalse(page.screen_rows)
        self.assertAlmostEqual(page.bri.value, .7)
