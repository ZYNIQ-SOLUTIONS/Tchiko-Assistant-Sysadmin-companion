"""Unit and live-Ollama integration tests for TchikoVoiceEngine (`tchiko/voice_engine.py`)."""

from __future__ import annotations

import math
import struct
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from tchiko.config_manager import ConfigManager
from tchiko.voice_engine import (
    VOICE_CHOICES,
    TchikoVoiceEngine,
    UtteranceTurnCoalescer,
    _PersistentPCMPlayer,
    _invoke_transcript_callback,
    combine_utterance_segments,
    compute_pcm16_rms,
    compute_pcm16_zcr,
    detect_instant_voice_control,
    has_wake_word,
    is_bare_wake_phrase,
    is_stt_hallucination,
    is_utterance_incomplete,
    is_voice_like_frame,
    normalize_transcript,
    pcm16_to_wav_bytes,
    prepare_speech_text,
    split_speech_sentences,
    trim_pcm16_silence,
)


def _ollama_has_lfm3_audio() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5) as r:
            body = r.read().decode("utf-8", errors="ignore")
            return "lfm3-audio:2b" in body
    except Exception:
        return False


class TestVoiceEngineUnit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self.tmp.name) / "settings.json")
        self.engine = TchikoVoiceEngine(self.cfg)

    def tearDown(self) -> None:
        self.engine.stop_live()
        self.tmp.cleanup()

    def test_vllm_tts_url_keeps_legacy_only_when_base_key_absent(self) -> None:
        self.cfg.data.setdefault("voice", {})["vllm_tts_url"] = "http://127.0.0.1:8123"
        self.cfg.data["voice"].pop("vllm_tts_base_url", None)
        self.assertEqual(self.engine._vllm_tts_url(), "http://127.0.0.1:8123")
        self.cfg.data["voice"]["vllm_tts_base_url"] = ""
        self.assertIsNone(self.engine._vllm_tts_url())

    def test_stale_listen_loop_closes_recorder_spawned_after_stop(self) -> None:
        spawned = threading.Event()
        release = threading.Event()
        closed: list[object] = []

        class _Proc:
            def __init__(self) -> None:
                self.stdout = object()

            def poll(self) -> None:
                return None

            def terminate(self) -> None:
                closed.append(self)

            def wait(self, timeout: float = 0) -> int:
                return 0

            def kill(self) -> None:
                closed.append(self)

        proc = _Proc()

        def _spawn() -> _Proc:
            spawned.set()
            release.wait(2.0)
            return proc

        self.engine._spawn_recorder = _spawn  # type: ignore[method-assign]
        self.engine._listen_gen = 1
        self.engine._active = True
        worker = threading.Thread(target=self.engine._listen_loop, args=(1,))
        worker.start()
        self.assertTrue(spawned.wait(1.0))
        self.engine._active = False
        self.engine._stop_event.set()
        self.engine._listen_gen = 2
        release.set()
        worker.join(timeout=2.0)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.engine._record_proc)
        self.assertIn(proc, closed)

    def test_start_live_does_not_revive_a_stuck_listen_thread(self) -> None:
        stuck = threading.Event()
        started = threading.Event()

        def _stuck_loop(_listen_gen: int = 0) -> None:
            started.set()
            stuck.wait(8.0)

        self.engine._listen_loop = _stuck_loop  # type: ignore[method-assign]
        with patch("tchiko.voice_engine.shutil.which", return_value="/usr/bin/pw-record"):
            self.assertTrue(self.engine.start_live())
            self.assertTrue(started.wait(1.0))
            self.engine.stop_live()
            self.assertTrue(self.engine._listen_thread is not None and self.engine._listen_thread.is_alive())
            self.assertFalse(self.engine.start_live())
            self.assertFalse(self.engine.is_active)
        stuck.set()
        if self.engine._listen_thread is not None:
            self.engine._listen_thread.join(timeout=1.0)

    def test_prepare_speech_text_cleans_markdown_and_code(self) -> None:
        raw = "### ✅ Done!\nInstalled **Obsidian** from https://obsidian.md\n```bash\nsnap install obsidian\n```\nReady to launch."
        spoken = prepare_speech_text(raw)
        self.assertNotIn("```", spoken)
        self.assertNotIn("snap install", spoken)
        self.assertNotIn("https://", spoken)
        self.assertIn("Obsidian", spoken)
        self.assertIn("Ready to launch", spoken)

    def test_normalize_transcript_fixes_name_and_strips_wake_phrase(self) -> None:
        self.assertEqual(normalize_transcript("Hey Tico, install obsidian"), "install obsidian")
        self.assertEqual(normalize_transcript("OK Chico check docker"), "check docker")
        self.assertEqual(normalize_transcript("Tchiko, check disk space"), "check disk space")
        self.assertEqual(normalize_transcript("   "), "")

    def test_pcm_rms_and_wav_wrapping(self) -> None:
        silence = b"\x00\x00" * 400
        self.assertEqual(compute_pcm16_rms(silence), 0.0)
        tone = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(400))
        rms = compute_pcm16_rms(tone)
        self.assertGreater(rms, 7000.0)
        wav = pcm16_to_wav_bytes(tone, sample_rate=16000, channels=1)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertGreater(len(wav), len(tone))

    def test_should_speak_ack_policy(self) -> None:
        self.assertTrue(TchikoVoiceEngine.should_speak_ack("install obsidian"))
        self.assertTrue(TchikoVoiceEngine.should_speak_ack("/doctor"))
        self.assertFalse(TchikoVoiceEngine.should_speak_ack("hi"))
        self.assertFalse(TchikoVoiceEngine.should_speak_ack("thanks!"))

    def test_deterministic_fallback_ack_and_done_summary(self) -> None:
        with patch.object(self.engine, "_quick_llm_humanize", return_value=None):
            ack = self.engine.generate_start_ack("install obsidian")
            self.assertIn("installing", ack.lower())
            self.assertIn("obsidian", ack.lower())
            done = self.engine.generate_done_summary("install obsidian", "All done, Obsidian is ready.")
            self.assertIn("Obsidian", done)

    def test_voice_catalog_and_action_narration_briefs(self) -> None:
        self.assertGreaterEqual(len(VOICE_CHOICES), 30)
        b1 = TchikoVoiceEngine.describe_action_brief("run_shell_command", "{'command': 'snap install obsidian --classic'}")
        self.assertIn("obsidian", b1.lower())
        b2 = TchikoVoiceEngine.describe_action_brief("view_file_lines", "{'path': '/etc/nginx/nginx.conf'}")
        self.assertIn("nginx.conf", b2)
        b3 = TchikoVoiceEngine.describe_action_brief("diagnose_kubernetes", "{'namespace': 'prod'}")
        self.assertIn("prod", b3)
        b4 = TchikoVoiceEngine.describe_action_brief("analyze_screen", "{}")
        self.assertIn("screen", b4.lower())

        self.assertTrue(has_wake_word("Hey Tchiko install obsidian"))
        self.assertTrue(has_wake_word("hey tico check disk"))
        self.assertFalse(has_wake_word("random background chatter"))

    def test_natural_speech_normalization_sentences_and_hallucinations(self) -> None:
        spoken = prepare_speech_text("Updated /home/user/app/config.yaml in 45ms · freed 2.5GB.")
        self.assertIn("config.yaml", spoken)
        self.assertNotIn("/home/user", spoken)
        self.assertIn("45 milliseconds", spoken)
        self.assertIn("2.5 gigabytes", spoken)

        sents = split_speech_sentences("First sentence. Second sentence! Third one?")
        self.assertEqual(sents, ["First sentence.", "Second sentence!", "Third one?"])

        self.assertTrue(is_stt_hallucination("[BLANK_AUDIO]"))
        self.assertTrue(is_stt_hallucination("thank you."))
        self.assertFalse(is_stt_hallucination("open firefox"))

    def test_ack_rotation_and_pipelined_speak_interrupt(self) -> None:
        ack1 = self.engine.generate_start_ack("install obsidian")
        ack2 = self.engine.generate_start_ack("install obsidian")
        self.assertNotEqual(ack1, ack2)

        played: list[bytes] = []
        with (
            patch.object(self.engine, "synthesize_wav", side_effect=[b"RIFF1", b"RIFF2"]),
            patch.object(self.engine, "play_wav_bytes", side_effect=lambda w: played.append(w) or True),
        ):
            self.engine.speak("First sentence. Second sentence.", blocking=True, interrupt=True)
        self.assertEqual(len(played), 2)

    def test_vad_zcr_trim_and_adaptive_endpointing(self) -> None:
        # 440Hz tone at 16kHz has ZCR ~0.055 (well inside voice band)
        tone = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(320))
        zcr = compute_pcm16_zcr(tone)
        self.assertGreater(zcr, 0.02)
        self.assertLess(zcr, 0.20)
        self.assertTrue(is_voice_like_frame(compute_pcm16_rms(tone), zcr, 300.0))

        # Constant DC offset has high RMS but ZCR=0 -> rejected as non-voice
        dc = struct.pack("<320h", *([4000] * 320))
        self.assertEqual(compute_pcm16_zcr(dc), 0.0)
        self.assertFalse(is_voice_like_frame(compute_pcm16_rms(dc), 0.0, 300.0))

        # Silence trimming removes excess dead audio while preserving speech + margin
        silence = b"\x00\x00" * 16000  # 1.0s silence on each side
        padded = silence + (tone * 10) + silence
        trimmed = trim_pcm16_silence(padded, sample_rate=16000, threshold=300.0, pad_ms=100)
        self.assertLess(len(trimmed), len(padded) // 2)
        self.assertGreaterEqual(len(trimmed), len(tone) * 10)

        # Adaptive endpointing: short command < medium < long thought
        short_c = self.engine._adaptive_silence_chunks(40)   # 0.8s speech
        med_c = self.engine._adaptive_silence_chunks(150)    # 3.0s speech
        long_c = self.engine._adaptive_silence_chunks(300)   # 6.0s speech
        self.assertLessEqual(short_c, med_c)
        self.assertLess(med_c, long_c)

    def test_real_phonetic_wake_words_and_instant_controls(self) -> None:
        self.assertTrue(has_wake_word("Hey, Chico, check my disk space."))
        self.assertTrue(has_wake_word("Hey to choke open firefox"))
        self.assertTrue(has_wake_word("Hey, teacher, check disk"))
        self.assertEqual(normalize_transcript("Hey, Chico, check my disk space."), "check my disk space.")
        self.assertEqual(
            normalize_transcript("Hey to choke open firefox and navigate to facebook."),
            "open firefox and navigate to facebook.",
        )
        self.assertEqual(normalize_transcript("Hey, teacher, check my disk space."), "check my disk space.")

        self.assertEqual(detect_instant_voice_control("stop talking"), "mute_speech")
        self.assertEqual(detect_instant_voice_control("please be quiet!"), "mute_speech")
        self.assertEqual(detect_instant_voice_control("stop desktop control"), "stop_desktop")
        self.assertEqual(detect_instant_voice_control("repeat that"), "repeat_last")
        self.assertIsNone(detect_instant_voice_control("open firefox"))

    def test_voice_stream_session_streams_prose_and_skips_code_headers(self) -> None:
        # 1. Pure markdown heading + code block should NOT count as spoken prose
        with patch.object(self.engine, "_run_streaming_queue", side_effect=lambda q, _e, _s: None):
            sess = self.engine.start_stream_session()
            sess.feed("### 💾 Disk Space\n```text\n/dev/nvme0n1 42%\n```\n")
            spoke = sess.finish()
            self.assertFalse(spoke)

        # 2. Conversational prose flushes immediately on first sentence boundary
        first_hit = []
        with patch.object(self.engine, "_run_streaming_queue", side_effect=lambda q, _e, _s: None):
            sess2 = self.engine.start_stream_session(on_first_spoken=lambda: first_hit.append(True))
            sess2.feed("I checked your disk ")
            self.assertEqual(first_hit, [])
            sess2.feed("and everything looks healthy. ")
            self.assertEqual(first_hit, [True])
            sess2.feed("You have 140GB free.")
            spoke2 = sess2.finish()
            self.assertTrue(spoke2)
            self.assertIn("140 gigabytes", sess2.spoken_text)

    def test_pcm_player_odd_byte_alignment_and_rms(self) -> None:
        rms_vals: list[float] = []
        written = bytearray()

        class _FakeStdin:
            def write(self, b: bytes) -> int:
                written.extend(b)
                return len(b)

            def close(self) -> None:
                pass

        class _FakeProc:
            stdin = _FakeStdin()

            def poll(self):
                return None

            def wait(self, timeout=None):
                return 0

            def terminate(self):
                pass

        player = _PersistentPCMPlayer(sample_rate=24000, on_rms=rms_vals.append)
        player._proc = _FakeProc()  # type: ignore[assignment]
        # Send odd-length chunks: 3 bytes then 3 bytes -> 6 bytes total aligned as 2 then 4
        self.assertTrue(player.write_pcm(b"\x10\x20\x30"))
        self.assertEqual(len(written), 2)
        self.assertTrue(player.write_pcm(b"\x40\x50\x60"))
        self.assertEqual(len(written), 6)
        self.assertEqual(bytes(written), b"\x10\x20\x30\x40\x50\x60")
        self.assertTrue(len(rms_vals) >= 2)
        player.finish()

    def test_self_echo_filter_blocks_bluetooth_tail_echo(self) -> None:
        import time

        now = time.monotonic()
        self.engine._last_spoken_text = "I opened Firefox for you. Let me know if you need anything else!"
        self.engine._last_speak_end = now - 0.5
        self.assertTrue(self.engine._is_self_echo("anything else", now=now))
        self.assertFalse(self.engine._is_self_echo("check my disk space", now=now))
        # Expired echo window (>2.2s) allows even matching words
        self.assertFalse(self.engine._is_self_echo("anything else", now=now + 3.0))

    def test_utterance_coalescing_combines_fragmented_pauses_into_one_turn(self) -> None:
        import time

        self.assertTrue(is_bare_wake_phrase("Hey Tchiko"))
        self.assertTrue(is_bare_wake_phrase("Hey, Chico."))
        self.assertFalse(is_bare_wake_phrase("Hey Tchiko open firefox"))

        self.assertTrue(is_utterance_incomplete("open firefox and"))
        self.assertTrue(is_utterance_incomplete("can you check"))
        self.assertFalse(is_utterance_incomplete("open firefox and navigate to facebook"))

        self.assertEqual(
            combine_utterance_segments(["Hey Tchiko", "Open Firefox.", "And navigate to Facebook."]),
            "Open Firefox and navigate to Facebook.",
        )

        flushed: list[str] = []
        coalescer = UtteranceTurnCoalescer(
            on_flush=flushed.append,
            get_complete_wait=lambda: 0.12,
            get_incomplete_wait=lambda: 0.25,
        )
        # User says "Open Firefox." -> pauses 60ms -> resumes speaking before 120ms timer fires!
        coalescer.add_segment("Open Firefox.")
        time.sleep(0.06)
        coalescer.notify_speech_started()
        time.sleep(0.10)  # Longer than complete_wait, but paused because user is speaking!
        self.assertEqual(flushed, [])
        coalescer.add_segment("And navigate to Facebook.")
        time.sleep(0.20)
        self.assertEqual(flushed, ["Open Firefox and navigate to Facebook."])

    def test_classify_voice_turn_separates_talk_from_tasks(self) -> None:
        # Fast deterministic tasks -> must go to Gemini / Agent
        for cmd in (
            "open firefox and navigate to facebook",
            "check my disk space",
            "what's using port 8000",
            "look at my screen",
            "scroll down",
            "/doctor",
        ):
            self.assertEqual(self.engine.classify_voice_turn(cmd), "task", f"Expected task for {cmd!r}")

        # Fast deterministic casual talk -> stay local, never bother Gemini
        for chat in ("hi", "how's it going?", "thanks so much", "tell me a joke", "cool!"):
            self.assertEqual(self.engine.classify_voice_turn(chat), "talk", f"Expected talk for {chat!r}")

        # Nuanced natural speech -> delegates to local semantic classifier
        with patch.object(self.engine, "_quick_llm_humanize", return_value="TALK"):
            self.assertEqual(
                self.engine.classify_voice_turn("I have been coding all day and I feel tired"),
                "talk",
            )
        with patch.object(self.engine, "_quick_llm_humanize", return_value="TASK"):
            self.assertEqual(
                self.engine.classify_voice_turn("my laptop fan has been spinning loudly lately"),
                "task",
            )

    @unittest.skipUnless(_ollama_has_lfm3_audio(), "Local Ollama lfm3-audio:2b not running")
    def test_live_lfm3_audio_tts_stt_and_humanized_flow(self) -> None:
        # 1. Humanized start ack
        ack = self.engine.generate_start_ack("install obsidian")
        self.assertTrue(len(ack) >= 5)

        # 2. Synthesize spoken command -> WAV via lfm3-audio:2b /v1/audio/speech
        wav = self.engine.synthesize_wav("Hey Tchiko, install Obsidian.")
        self.assertIsNotNone(wav)
        assert wav is not None
        self.assertEqual(wav[:4], b"RIFF")

        # 3. Transcribe WAV -> text via lfm3-audio:2b /v1/audio/transcriptions
        transcript = self.engine.transcribe_wav(wav)
        self.assertIsNotNone(transcript)
        assert transcript is not None
        cleaned = normalize_transcript(transcript)
        self.assertIn("obsidian", cleaned.lower())

        # 4. Humanized completion summary
        done = self.engine.generate_done_summary(
            "install obsidian",
            "✅ Installed Obsidian v1.8.10 via snap (`snap install obsidian --classic`). You can launch it now.",
        )
        self.assertTrue(len(done) >= 5)


class TestUtteranceGenerationHooks(unittest.TestCase):
    def test_barge_in_and_onset_share_speech_start_hook(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        engine = TchikoVoiceEngine(cfg)
        seen: list[str] = []
        engine.on_speech_onset = lambda: seen.append("onset")
        engine.speech_timer = type("Timer", (), {"mark_speech_onset": staticmethod(lambda: (_ for _ in ()).throw(RuntimeError("timer")))})()
        engine._begin_heard_speech()
        deadline = time.monotonic() + 1.0
        while not seen and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(seen, ["onset"])

    def test_final_transcript_keeps_the_generation_bound_to_its_audio(self) -> None:
        from types import SimpleNamespace

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[tuple[str, int]] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=lambda text, gen=0: flushed.append((text, gen)))
        engine._active = True
        finished: list[int] = []
        upgrade = SimpleNamespace(
            utterance_gen=4,
            finish_utterance=finished.append,
            begin_utterance=lambda: 5,
        )

        def _transcribe(_wav: bytes, on_partial=None) -> str:
            upgrade.utterance_gen = 5
            if on_partial is not None:
                on_partial("scroll down")
            return "scroll down"

        engine.live_upgrade = upgrade
        engine.on_partial_transcript = lambda _text, _gen=0: None
        with patch.object(engine, "transcribe_wav", side_effect=_transcribe):
            engine._handle_captured_pcm(b"\x00\x00" * 1600, utterance_gen=4)
        self.assertEqual(finished, [4])
        self.assertEqual(flushed, [("scroll down", 4)])

    def test_late_partial_keeps_the_generation_of_its_own_audio(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        engine = TchikoVoiceEngine(cfg)
        seen: list[tuple[str, int]] = []
        engine.on_partial_transcript = lambda text, gen=0: seen.append((text, gen))
        engine._deliver_partial("open firefox", 3)
        self.assertEqual(seen, [("open firefox", 3)])

    def test_callback_typeerror_is_not_retried_as_one_argument(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        engine = TchikoVoiceEngine(cfg)
        calls: list[tuple[str, ...]] = []

        def _partial(text: str, generation: int = 0) -> None:
            calls.append((text, str(generation)))
            raise TypeError("callback failed after recording the partial")

        engine.on_partial_transcript = _partial
        with self.assertRaises(TypeError):
            engine._deliver_partial("open firefox", 4)
        self.assertEqual(calls, [("open firefox", "4")])

        flushed: list[str] = []
        engine.on_transcript = flushed.append
        engine._active = True
        engine._dispatch_combined_turn("scroll down", 4)
        self.assertEqual(flushed, ["scroll down"])

    def test_stt_worker_keeps_the_generation_captured_with_the_audio(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        seen: list[int] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=lambda _text, gen=0: seen.append(int(gen)))
        engine._active = True
        engine._active_speech_gen = 9
        engine._stt_sem.acquire()

        def _transcribe(_wav: bytes, on_partial=None) -> str:
            engine._active_speech_gen = 10
            return "scroll down"

        with patch.object(engine, "transcribe_wav", side_effect=_transcribe):
            engine._run_stt_worker(b"\x00\x00" * 1600, utterance_gen=8)
        self.assertEqual(seen, [8])

    def test_scheduled_partial_keeps_the_generation_of_its_audio(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        engine = TchikoVoiceEngine(cfg)
        seen: list[tuple[str, int]] = []
        done = threading.Event()

        def _partial(text: str, generation: int = 0) -> None:
            seen.append((text, int(generation)))
            done.set()

        engine.on_partial_transcript = _partial
        engine._active_speech_gen = 6

        def _transcribe(_wav: bytes, _config: object, timeout: int = 4, on_partial=None) -> str:
            engine._active_speech_gen = 7
            if on_partial is not None:
                on_partial("open firefox")
            return "open firefox"

        with patch("tchiko.streaming_stt.transcribe_live", side_effect=_transcribe):
            engine._schedule_partial_transcript(b"\x00\x00" * 16000, utterance_gen=6)
            self.assertTrue(done.wait(2.0))
        self.assertTrue(seen)
        self.assertTrue(all(generation == 6 for _text, generation in seen))

    def test_prior_session_transcript_is_dropped_after_restart(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[str] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=lambda text, gen=0: flushed.append(text))
        engine._active = True
        engine._live_session = 1
        engine._dispatch_combined_turn("open firefox", 4, session=1)
        self.assertEqual(flushed, ["open firefox"])

        engine._live_session = 2
        engine._active = True
        engine._dispatch_combined_turn("open firefox", 4, session=1)
        self.assertEqual(flushed, ["open firefox"])

    def test_late_stt_from_stopped_session_does_not_run_after_restart(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[str] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=lambda text, gen=0: flushed.append(text))
        engine._active = True
        engine._live_session = 3
        entered = threading.Event()
        release = threading.Event()

        def _transcribe(_wav: bytes, on_partial=None) -> str:
            entered.set()
            self.assertTrue(release.wait(2.0))
            return "scroll down"

        with patch.object(engine, "transcribe_wav", side_effect=_transcribe):
            worker = threading.Thread(
                target=engine._handle_captured_pcm,
                args=(b"\x00\x00" * 1600,),
                kwargs={"utterance_gen": 4, "session": 3},
            )
            worker.start()
            self.assertTrue(entered.wait(2.0))
            engine._active = False
            engine._live_session = 4
            engine._active = True
            engine._live_session = 5
            release.set()
            worker.join(2.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(flushed, [])

    def test_prior_session_callback_receives_session(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        seen: list[tuple[str, int, int]] = []
        engine = TchikoVoiceEngine(
            cfg,
            on_transcript=lambda text, gen=0, session=0: seen.append((text, int(gen), int(session))),
        )
        engine._active = True
        engine._live_session = 4
        engine._dispatch_combined_turn("scroll down", 2, session=4)
        self.assertEqual(seen, [("scroll down", 2, 4)])

    def test_old_session_segment_does_not_join_new_session(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[str] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=lambda text, gen=0: flushed.append(text))
        engine._active = True
        engine._live_session = 1
        entered = threading.Event()
        release = threading.Event()
        original_add = engine._turn_coalescer.add_segment

        def _paused_add(text: str, generation: int = 0, session: int = 0) -> None:
            entered.set()
            self.assertTrue(release.wait(2.0))
            original_add(text, generation, session)

        engine._turn_coalescer.add_segment = _paused_add  # type: ignore[method-assign]

        def _transcribe(_wav: bytes, on_partial=None) -> str:
            return "open the settings panel"

        with patch.object(engine, "transcribe_wav", side_effect=_transcribe):
            worker = threading.Thread(
                target=engine._handle_captured_pcm,
                args=(b"\x00\x00" * 1600,),
                kwargs={"utterance_gen": 4, "session": 1},
            )
            worker.start()
            self.assertTrue(entered.wait(2.0))
            engine.invalidate_live_session()
            engine._active = True
            engine._live_session = 3
            release.set()
            worker.join(2.0)
        self.assertFalse(worker.is_alive())
        engine._turn_coalescer.add_segment = original_add  # type: ignore[method-assign]
        engine._turn_coalescer.add_segment("scroll down", 1, 3)
        engine._turn_coalescer.flush_now()
        self.assertEqual(flushed, ["scroll down"])

    def test_transcript_callback_passes_session_only_when_named(self) -> None:
        seen: list[tuple[object, ...]] = []

        def named(text: str, generation: int, session: int = 0) -> None:
            seen.append(("named", text, generation, session))

        def legacy(text: str, generation: int, context: str = "keep") -> None:
            seen.append(("legacy", text, generation, context))

        def varargs(*args: object, session: int = 0) -> None:
            seen.append(("varargs", args, session))

        def keyword_only(text: str, *, session: int) -> None:
            seen.append(("keyword", text, session))

        def text_and_session(text: str, *, session: int) -> None:
            seen.append(("text-session", text, session))

        class _HiddenSignature:
            @property
            def __signature__(self):
                raise ValueError("signature unavailable")

            def __call__(self, text: str, generation: int, session: int) -> None:
                seen.append(("hidden", text, generation, session))

        _invoke_transcript_callback(named, "scroll down", 2, 4)
        _invoke_transcript_callback(legacy, "scroll down", 2, 4)
        _invoke_transcript_callback(varargs, "scroll down", 2, 4)
        _invoke_transcript_callback(keyword_only, "scroll down", 2, 4)
        _invoke_transcript_callback(text_and_session, "scroll down", 2, 4)
        _invoke_transcript_callback(_HiddenSignature(), "scroll down", 2, 4)
        self.assertEqual(
            seen,
            [
                ("named", "scroll down", 2, 4),
                ("legacy", "scroll down", 2, "keep"),
                ("varargs", ("scroll down", 2), 4),
                ("keyword", "scroll down", 4),
                ("text-session", "scroll down", 4),
                ("hidden", "scroll down", 2, 4),
            ],
        )

    def test_stale_segment_does_not_flush_while_user_is_speaking(self) -> None:
        flushed: list[str] = []
        coalescer = UtteranceTurnCoalescer(
            on_flush=flushed.append,
            get_complete_wait=lambda: 0.05,
            get_incomplete_wait=lambda: 0.05,
        )
        self.addCleanup(coalescer.clear)
        coalescer.add_segment("scroll down", 1, 3)
        coalescer.notify_speech_started()
        coalescer.add_segment("old command", 4, 1)
        time.sleep(0.2)
        self.assertEqual(flushed, [])
        self.assertTrue(coalescer.is_user_speaking)
        self.assertEqual(coalescer.pending_text, "scroll down")
        coalescer.notify_speech_ended_no_text()
        deadline = time.monotonic() + 1.0
        while not flushed and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(flushed, ["scroll down"])

    def test_stale_segment_reschedules_newer_buffered_turn(self) -> None:
        flushed: list[str] = []
        coalescer = UtteranceTurnCoalescer(
            on_flush=flushed.append,
            get_complete_wait=lambda: 0.05,
            get_incomplete_wait=lambda: 0.05,
        )
        self.addCleanup(coalescer.clear)
        coalescer.add_segment("scroll down", 1, 3)
        with coalescer._lock:
            coalescer._cancel_timer_locked()
            coalescer._user_speaking = False
        coalescer.add_segment("old command", 4, 1)
        deadline = time.monotonic() + 1.0
        while not flushed and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(flushed, ["scroll down"])


if __name__ == "__main__":
    unittest.main()
