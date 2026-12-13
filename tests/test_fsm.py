"""Phase 4 tests: FSM transition table, hybrid VAD+mute gate, and < 100 ms E-Stop halt."""

from __future__ import annotations

from layer2_player.player import PlaybackEngine
from layer3_control.estop import EStopController
from layer3_control.fsm import ControllerFSM
from layer3_control.hotkeys import HotkeyRouter
from layer3_control.mic_gate import HybridSpeechGate, parse_pactl_default_mute


def test_fsm_transition_table() -> None:
    fsm = ControllerFSM()
    assert fsm.state == "IDLE"
    assert fsm.transition("SPEAKING", trigger="mic_gate")
    assert fsm.state == "SPEAKING"
    assert fsm.transition("IDLE", trigger="silence")
    assert not fsm.transition("NONEXISTENT", trigger="bad")
    assert fsm.state == "IDLE"


def test_hybrid_speech_gate_logic() -> None:
    gate = HybridSpeechGate(hangover_ms=300.0)
    t0 = 1_000_000_000
    assert gate.update(vad_active=False, os_unmuted=True, now_ns=t0) is False
    assert gate.update(vad_active=True, os_unmuted=True, now_ns=t0 + 10_000_000) is True
    # Within 300ms hangover while unmuted -> stays True
    assert gate.update(vad_active=False, os_unmuted=True, now_ns=t0 + 200_000_000) is True
    # Past 300ms hangover -> False
    assert gate.update(vad_active=False, os_unmuted=True, now_ns=t0 + 400_000_000) is False
    # If OS muted, hangover does not keep it open
    assert gate.update(vad_active=True, os_unmuted=False, now_ns=t0 + 500_000_000) is True
    assert gate.update(vad_active=False, os_unmuted=False, now_ns=t0 + 550_000_000) is False


def test_pactl_mute_parser() -> None:
    assert parse_pactl_default_mute("Source #1\n\tMute: no\n") is True
    assert parse_pactl_default_mute("Source #1\n\tMute: yes\n") is False


def test_estop_halts_under_100ms() -> None:
    halted_flag = {"called": False}
    fsm = ControllerFSM(initial_state="SPEAKING")
    estop = EStopController(fsm=fsm, on_halt=lambda: halted_flag.__setitem__("called", True))
    ms = estop.trigger(source="usb_relay")
    assert halted_flag["called"] is True
    assert fsm.state == "HALTED"
    assert ms < 100.0


def test_hotkey_router_switches_and_triggers_estop() -> None:
    halted = {"flag": False}
    fsm = ControllerFSM(initial_state="IDLE")
    player = PlaybackEngine(synthetic_shape=(16, 16, 3))
    estop = EStopController(fsm=fsm, on_halt=lambda: halted.__setitem__("flag", True))
    router = HotkeyRouter(fsm=fsm, player=player, estop=estop)

    assert router.handle_key("2") == "SPEAKING"
    assert router.state.use_generated is True
    assert router.state.manual_override is True

    assert router.handle_key("b") == "GESTURE_BLINK"
    assert router.handle_key("1") == "IDLE"
    assert router.state.use_generated is False

    assert router.handle_key("q") == "estop"
    assert halted["flag"] is True
    assert fsm.state == "HALTED"

