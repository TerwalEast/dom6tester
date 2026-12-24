"""Replay UI automation uses only the authenticated, disposable game window."""
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from dom6arena.jobs import recapture, turn_trace
from dom6arena.platforms import combat_capture as capture, replay_controls as controls


class AutoTests(TestCase):
    @patch.object(turn_trace.trn_parse, "vcr_ranges", return_value=[(0,1),(2,3)])
    def test_select_second_report_without_guessing_order(self, ranges):
        first, second = dict(province=7,seed=456), dict(province=7,seed=610)
        reports = [first,second]
        args = (capture, 12, {"auto":True}, b"turn")
        self.assertEqual(turn_trace.selection(*args, reports, second), {"auto": (12,610)})
        with self.assertRaisesRegex(ValueError, "唯一定位"):
            turn_trace.selection(*args, [second,second], second)
        with self.assertRaisesRegex(ValueError, "唯一定位"):
            turn_trace.selection(*args, [first], first)
        self.assertEqual(turn_trace.selection(capture,12,{},b"turn",reports,second), {})

    @patch.object(capture,"verify")
    def test_local_pipe_closed_after_use_and_never_echoed(self, verify):
        supplied = "SampleX27!"
        with recapture._viewer_input(supplied) as (kwargs,options):
            args = capture.auto_replay_command("engine","Test",12,610,**kwargs)
            self.assertNotIn(supplied," ".join(args))
            fd = options["pass_fds"][0]
            self.assertIn("input_fd="+str(fd), " ".join(args))
            self.assertEqual(os.read(fd,65),supplied.encode())
        with self.assertRaises(OSError):
            os.fstat(fd)
        with recapture._viewer_input("") as result:
            self.assertEqual(result, ({},{}))
        for invalid in ["a\nb", "a"*65, "中文", 9]:
            with self.assertRaises(ValueError), recapture._viewer_input(invalid):
                self.fail("unexpected input")

    def test_typing_only_in_first_matching_prompt(self):
        self.assertFalse(controls.prompt(b"Viewmessages player 12 game 'Test'",12))
        log=b"enterpassword 12 (old '')\n"
        self.assertTrue(controls.prompt(log,12))
        self.assertFalse(controls.prompt(log,11))
        self.assertFalse(controls.prompt(log*2,12))
        for ch in range(32,127):
            code, literal, plain, shift=controls.key_info(ch)
            self.assertEqual(int(literal[1:],8),ch)
            self.assertLessEqual(code,50)
            self.assertRegex(plain, r"^\\[0-7]{3}$")
            self.assertEqual(shift,literal!=plain)
        self.assertEqual(controls.key_info(ord("t"))[0],17)

    def test_menu_only_after_authentication_and_only_matching_player(self):
        player, choice = Mock(),Mock()
        player.GetValueAsUnsigned.return_value=12
        choice.GetValueAsUnsigned.side_effect=[456,456,610]
        frame = Mock()
        frame.FindRegister.side_effect={"x0":player, "x2":choice}.get
        bp = Mock()
        with patch.object(controls,"Path") as path, patch.multiple(controls,create=True,_step=1,_nation=12,_seed=610):
            controls.select_report(frame,bp,{})
            frame.FindRegister.assert_not_called()
            controls._step=2
            controls.select_report(frame,bp,{})
            choice.SetValueFromCString.assert_called_once_with("610")
            path.assert_not_called()
            player.GetValueAsUnsigned.return_value=17
            controls.select_report(frame,bp,{})
            choice.SetValueFromCString.assert_called_once()
            path.assert_called_once_with("replay.error")

    @patch.object(controls,"post_event",return_value=True)
    @patch.object(controls,"Path")
    def test_only_one_entry_and_suppress_remaining_keys_on_transition(self, path, post):
        file = path.return_value
        file.exists.return_value = True
        frame,bp=Mock(),Mock()
        with patch.multiple(controls,create=True,_step=1,_nation=12,_seed=610,_input=bytearray(b"a\r"),_next_key=0):
            file.read_bytes.return_value=b"enterpassword 17 (old '')\n"
            controls.draw(frame,bp,{})
            post.assert_not_called()
            file.read_bytes.return_value=b"enterpassword 12 (old '')\n"
            with patch.object(controls.time,"monotonic",side_effect=[1,2,3]):
                for _ in range(4):
                    controls.draw(frame,bp,{})
            self.assertEqual(post.call_count,2)
            self.assertEqual(post.call_args.args[1:],controls.KEYS[0])
            controls._input=bytearray(b"x")
            file.read_bytes.return_value+=b"Viewmessages player 12 game 'Test'\n"
            controls.draw(frame,bp,{})
            self.assertFalse(controls._input)
            self.assertEqual(post.call_args.args[1:],controls.KEYS[1])
            self.assertEqual(controls._step,2)
            file.read_bytes.return_value+=b"Playvcr lnr7 def6 att12 incstle0 seed610 checksums304\nmodechange: mode 1, oldmode 4\n"
            controls.draw(frame,bp,{})
            self.assertEqual(post.call_args.args[1:],controls.KEYS[2])
            bp.GetBreakpoint.return_value.SetEnabled.assert_called_with(False)
