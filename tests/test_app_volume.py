import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from wisland.services.audio import AudioService
from wisland.ui.pages.system import ControlsPage


def session(path, level, muted=False, state=1):
    volume = Mock()
    volume.GetMasterVolume.return_value = level
    volume.GetMute.return_value = muted
    return SimpleNamespace(State=state, ProcessId=12 if path else 0,
                           Process=SimpleNamespace(exe=lambda: path), SimpleAudioVolume=volume)


class AppAudioTests(unittest.TestCase):
    def test_changes_only_selected_app_and_rejects_stale_device(self):
        audio = AudioService()
        device = Mock()
        device.GetId.return_value = "speakers"
        first = session(r"C:\Apps\Player.exe", .4, True)
        second = session(r"c:\apps\PLAYER.exe", .6)
        browser = session(r"C:\Apps\Browser.exe", .8)
        expired = session(r"C:\Apps\Closed.exe", .5, state=2)
        exited = session(r"C:\Apps\Exited.exe", .3, state=0)
        exited.Process = None
        system = session(None, .2)
        with patch.object(audio, "_mixer_device", return_value=device), patch.object(
                audio, "_sessions", return_value=[first, second, expired, exited, browser, system]):
            groups = audio.app_volumes()
            self.assertEqual(len(groups), 3)
            key = next(key for key, (_, level, _) in groups.items() if level == .6)
            self.assertFalse(groups[key][2])
            audio.set_app_volume(key, .34)
            for s in (first, second):
                s.SimpleAudioVolume.SetMasterVolume.assert_called_once_with(.34, None)
            first.SimpleAudioVolume.SetMute.assert_called_once_with(False, None)
            for s in (browser, expired, system):
                s.SimpleAudioVolume.SetMasterVolume.assert_not_called()
            audio.set_app_volume(key, muted=True)
            second.SimpleAudioVolume.SetMute.assert_called_once_with(True, None)
            device.GetId.return_value = "headphones"
            audio.set_app_volume(key, .7)
            self.assertEqual(second.SimpleAudioVolume.SetMasterVolume.call_count, 1)
            self.assertFalse(audio._app_controls)

    def test_no_device_is_distinct_from_empty_list(self):
        audio = AudioService()
        with patch.object(audio, "_mixer_device", side_effect=OSError):
            self.assertIsNone(audio.app_volumes())
        with patch.object(audio, "_mixer_device"), patch.object(audio, "_sessions", return_value=[]):
            self.assertEqual(audio.app_volumes(), {})


class MixerPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_arrow_drag_refresh_and_collapse(self):
        ctx = Mock()
        ctx.mihome.visible.return_value = []
        ctx.mihome.state = []
        ctx.audio.app_volumes.return_value = {str(i): (f"应用 {i}", i / 10, False) for i in range(7)}
        page = ControlsPage(ctx)
        page.resize(616, 460)
        page.show()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        self.app.processEvents()
        base_height = page.preferred_height()
        self.assertFalse(page.mixer.isVisible())
        QTest.mouseClick(page.mixer_button, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertTrue(page.mixer.isVisible())
        self.assertGreater(page.preferred_height(), base_height)
        self.assertGreater(page.mixer.verticalScrollBar().maximum(), 0)
        row, _, slider = page.mixer.rows["0"]
        QTest.mouseClick(slider, QtCore.Qt.MouseButton.LeftButton, pos=slider.rect().center())
        args = ctx.audio.set_app_volume.call_args.args
        self.assertEqual(args[0], "0")
        self.assertAlmostEqual(args[1], .5, delta=.02)
        ctx.audio.set_volume.assert_not_called()
        updated = {"0": ("应用 0", .8, False), "new": ("新应用", .4, True)}
        ctx.audio.app_volumes.return_value = updated
        page.mixer.refresh()
        self.assertIs(page.mixer.rows["0"][0], row)
        self.assertEqual(set(page.mixer.rows), set(updated))
        self.assertEqual(slider.value, .8)
        ctx.audio.app_volumes.return_value = {}
        page.mixer.refresh()
        self.assertTrue(page.mixer.status.isVisible())
        QTest.mouseClick(page.mixer_button, QtCore.Qt.MouseButton.LeftButton)
        self.assertTrue(page.mixer.isHidden())
        self.assertFalse(page.mixer.timer.isActive())
        self.assertEqual(page.preferred_height(), base_height)
        ctx.audio.close_mixer.assert_called()
