import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets

from wisland.core.config import cfg
from wisland.services.lyrics import Lyrics
from wisland.ui.pages.home import HomePage


class LiveState(QtCore.QObject):
    running_changed = QtCore.Signal(bool)


class HomeMusicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with patch.dict(cfg.data, launcher=[{"name": str(i)} for i in range(12)]):
            cls.page = HomePage(SimpleNamespace(live=LiveState()))
        cls.page.resize(616, cls.page.preferred_height())
        cls.lyrics = Lyrics([(1, "第一行"), (3, "这一句很长0123456789" * 10), (12, "最后一行")], [])

    def setUp(self):
        self.page.set_music_effects(False, None)
        self.page.show()
        self.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.page.close()
        cls.page.deleteLater()
        cls.app.sendPostedEvents(cls.page, QtCore.QEvent.Type.DeferredDelete)
        del cls.page

    def test_lyrics_scroll_with_position_and_seek(self):
        self.page.set_music_effects(True, self.lyrics)
        strip = self.page.lyric_strip

        def frame(position):
            with patch.object(strip.progress, "current", return_value=position):
                return strip.grab().toImage()

        short = frame(2)
        self.assertNotEqual(frame(0), short)
        self.assertNotEqual(short, frame(3.15))
        self.assertNotEqual(frame(4), frame(9))
        self.assertNotEqual(frame(9), frame(13))
        self.assertEqual(frame(2), short)

    def test_full_width_lyrics_and_playback_states(self):
        page = self.page
        page.set_music_effects(True, self.lyrics)
        self.app.processEvents()
        self.assertTrue(page.lyric_strip.isVisible())
        self.assertTrue(page.lyric_strip.timer.isActive())
        self.assertEqual(page.lyric_strip.width(), page.contentsRect().width())
        self.assertEqual(page.lyric_strip.font().weight(), QtGui.QFont.Weight.Normal)
        self.assertEqual(page.lyric_strip.timer.timerType(), QtCore.Qt.TimerType.PreciseTimer)
        self.assertLessEqual(page.lyric_strip.timer.interval(), 17)
        media_position = page.media.geometry()
        page.hide()
        self.assertFalse(page.lyric_strip.timer.isActive())
        page.show()
        self.assertTrue(page.lyric_strip.timer.isActive())
        for playing, lyrics in ((False, self.lyrics), (True, None), (False, None)):
            page.set_music_effects(playing, lyrics)
            self.assertFalse(page.lyric_strip.isVisible())
            self.assertFalse(page.lyric_strip.timer.isActive())
            self.app.processEvents()
            self.assertEqual(page.media.geometry(), media_position)
            self.assertFalse(page.findChildren(QtWidgets.QScrollArea))
            self.assertEqual(page.pet.playing, playing)

    def test_notes_move_only_while_playing(self):
        pet = self.page.pet
        # Isolate the notes from eye movements and blinking.
        with patch.object(pet.face, "paint", new=lambda *args: None):
            self.page.set_music_effects(False, None)
            idle = pet.grab().toImage()
            self.page.set_music_effects(True, None)
            with patch("wisland.ui.pages.home.time.monotonic", return_value=2.5):
                first = pet.grab().toImage()
            with patch("wisland.ui.pages.home.time.monotonic", return_value=3.1):
                second = pet.grab().toImage()
            self.assertNotEqual(first, idle)
            self.assertNotEqual(first, second)
            self.page.set_music_effects(False, None)
            self.assertEqual(pet.grab().toImage(), idle)
