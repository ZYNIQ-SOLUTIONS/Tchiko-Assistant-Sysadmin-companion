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
from tchiko.model_probe_cache import invalidate_model_probe_cache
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
        invalidate_model_probe_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self.tmp.name) / "settings.json")
        self.engine = TchikoVoiceEngine(self.cfg)

    def tearDown(self) -> None:
        self.engine.stop_live()
        self.tmp.cleanup()
        invalidate_model_probe_cache()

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
    def setUp(self) -> None:
        invalidate_model_probe_cache()

    def tearDown(self) -> None:
        invalidate_model_probe_cache()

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


class TestM1LatencyAndCacheOptimizations(unittest.TestCase):
    def setUp(self) -> None:
        invalidate_model_probe_cache()

    def tearDown(self) -> None:
        from tchiko.streaming_stt import close_realtime_ws_pool

        close_realtime_ws_pool()
        invalidate_model_probe_cache()

    def test_direct_execute_mode_flushes_unmatched_and_phrasal_commands_immediately(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[str] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=lambda text, _gen=0: flushed.append(text))
        engine._active = True
        engine.set_direct_execute_mode(True)

        # Unmatched commands, phrasal verbs, WH-questions ending in prepositions, and trailing "please" flush immediately
        for phrase in (
            "tell me why the server is slow",
            "turn dark mode on",
            "what port is nginx running on",
            "check disk space please",
        ):
            flushed.clear()
            with patch.object(engine, "transcribe_wav", return_value=phrase):
                engine._handle_captured_pcm(b"\x00\x00" * 1600)
            self.assertEqual(flushed, [phrase], f"Expected immediate flush for {phrase!r}")

        # Genuine incomplete fragments and bare wake phrases still wait
        for incomplete in ("open firefox and", "install docker on"):
            flushed.clear()
            engine._turn_coalescer.clear()
            with patch.object(engine, "transcribe_wav", return_value=incomplete):
                engine._handle_captured_pcm(b"\x00\x00" * 1600)
            self.assertEqual(flushed, [], f"Expected wait for {incomplete!r}")
            self.assertTrue(engine._turn_coalescer.pending_text)

        engine._turn_coalescer.clear()
        flushed.clear()
        with patch.object(engine, "transcribe_wav", return_value="Hey Tchiko"):
            engine._handle_captured_pcm(b"\x00\x00" * 1600)
        self.assertEqual(flushed, [])

        # Disabling direct-execute restores grace wait for unmatched conversational queries
        engine.set_direct_execute_mode(False)
        with patch.object(engine, "transcribe_wav", return_value="tell me why the server is slow"):
            engine._handle_captured_pcm(b"\x00\x00" * 1600)
        self.assertEqual(flushed, [])
        engine._turn_coalescer.clear()

    def test_stt_sem_busy_queues_concurrent_utterances_without_dropping(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[str] = []
        done = threading.Event()
        first_entered = threading.Event()
        release_first = threading.Event()

        def _on_tx(text: str, _gen: int = 0) -> None:
            flushed.append(text)
            if len(flushed) >= 2:
                done.set()

        engine = TchikoVoiceEngine(cfg, on_transcript=_on_tx)
        engine._active = True
        engine.set_direct_execute_mode(True)
        call_idx = 0

        def _fake_transcribe(_wav: bytes, on_partial=None) -> str:
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                first_entered.set()
                release_first.wait(2.0)
                return "first command"
            return "second command"

        with patch.object(engine, "transcribe_wav", side_effect=_fake_transcribe):
            engine._enqueue_or_start_stt(b"\x00\x00" * 1600, 200.0, 1, 0)
            self.assertTrue(first_entered.wait(1.0))
            # While worker 1 holds _stt_sem, enqueue a second utterance
            engine._enqueue_or_start_stt(b"\x00\x00" * 1600, 200.0, 2, 0)
            release_first.set()
            self.assertTrue(done.wait(2.0))
        self.assertEqual(flushed, ["first command", "second command"])

    def test_realtime_ws_preserves_final_on_idle_close_eof_and_reuses_socket(self) -> None:
        import base64
        import hashlib
        import json
        import socket as _sock
        import struct as _struct

        from tchiko.streaming_stt import close_realtime_ws_pool, transcribe_realtime

        def _ws_recv_frame(conn: _sock.socket) -> tuple[int, bytes]:
            hdr = conn.recv(2)
            while len(hdr) < 2:
                c = conn.recv(2 - len(hdr))
                if not c:
                    return 0x8, b""
                hdr += c
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            n = hdr[1] & 0x7F
            if n == 126:
                n = _struct.unpack("!H", conn.recv(2))[0]
            elif n == 127:
                n = _struct.unpack("!Q", conn.recv(8))[0]
            mask = conn.recv(4) if masked else b""
            buf = b""
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    break
                buf += chunk
            if masked:
                buf = bytes(b ^ mask[i % 4] for i, b in enumerate(buf))
            return opcode, buf

        def _ws_send_frame(conn: _sock.socket, opcode: int, payload: bytes) -> None:
            hdr = bytearray([0x80 | (opcode & 0x0F)])
            n = len(payload)
            if n < 126:
                hdr.append(n)
            elif n < 65536:
                hdr.append(126)
                hdr.extend(_struct.pack("!H", n))
            else:
                hdr.append(127)
                hdr.extend(_struct.pack("!Q", n))
            conn.sendall(bytes(hdr) + payload)

        def _run_ws_server(behavior: str):
            srv = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
            srv.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(8)
            port = srv.getsockname()[1]
            accepts = {"n": 0}
            stop_flag = threading.Event()

            def _serve() -> None:
                srv.settimeout(0.2)
                while not stop_flag.is_set():
                    try:
                        conn, _ = srv.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    accepts["n"] += 1
                    try:
                        buf = b""
                        while b"\r\n\r\n" not in buf:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            buf += chunk
                        key = ""
                        for line in buf.decode("latin1").splitlines():
                            if line.lower().startswith("sec-websocket-key:"):
                                key = line.split(":", 1)[1].strip()
                        accept_val = base64.b64encode(
                            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
                        ).decode()
                        conn.sendall(
                            (
                                "HTTP/1.1 101 Switching Protocols\r\n"
                                "Upgrade: websocket\r\n"
                                "Connection: Upgrade\r\n"
                                f"Sec-WebSocket-Accept: {accept_val}\r\n\r\n"
                            ).encode()
                        )
                        conn.settimeout(2.0)
                        while not stop_flag.is_set():
                            op, data = _ws_recv_frame(conn)
                            if op == 0x8:
                                break
                            msg = json.loads(data.decode("utf-8"))
                            if msg.get("type") == "input_audio_buffer.commit":
                                if behavior == "close_frame":
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps({"type": "transcript", "text": "check disk space"}).encode(),
                                    )
                                    _ws_send_frame(conn, 0x8, b"")
                                    break
                                if behavior == "tcp_eof":
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps({"type": "transcript", "text": "check disk space"}).encode(),
                                    )
                                    break
                                if behavior == "unrecognized_idle":
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps({"type": "custom.transcript", "text": "check disk space"}).encode(),
                                    )
                                    time.sleep(0.5)
                                    break
                                # reuse_done: send completion event and keep socket open for next turn
                                _ws_send_frame(
                                    conn,
                                    0x1,
                                    json.dumps({"type": "transcription.done", "text": "check disk space"}).encode(),
                                )
                    except Exception:
                        pass
                    finally:
                        try:
                            conn.close()
                        except Exception:
                            pass

            t = threading.Thread(target=_serve, daemon=True)
            t.start()
            return srv, port, accepts, stop_flag, t

        for mode in ("close_frame", "tcp_eof", "unrecognized_idle"):
            close_realtime_ws_pool()
            srv, port, _acc, stop_flag, t = _run_ws_server(mode)
            try:
                t0 = time.monotonic()
                txt = transcribe_realtime(
                    b"RIFF",
                    base_url=f"http://127.0.0.1:{port}",
                    model="voxtral",
                    timeout=3.0,
                )
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertEqual(txt, "check disk space", f"mode={mode}")
                self.assertLess(elapsed_ms, 800.0, f"mode={mode} took {elapsed_ms:.1f}ms")
            finally:
                stop_flag.set()
                srv.close()
                t.join(timeout=1.0)

        # Persistent WS reuse across consecutive turns
        close_realtime_ws_pool()
        srv, port, accepts, stop_flag, t = _run_ws_server("reuse_done")
        try:
            for _ in range(3):
                txt = transcribe_realtime(
                    b"RIFF",
                    base_url=f"http://127.0.0.1:{port}",
                    model="voxtral",
                    timeout=2.0,
                )
                self.assertEqual(txt, "check disk space")
            self.assertEqual(accepts["n"], 1)
        finally:
            close_realtime_ws_pool()
            stop_flag.set()
            srv.close()
            t.join(timeout=1.0)

    def test_transcribe_live_preserves_other_endpoints_and_fails_over(self) -> None:
        import json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from tchiko.model_probe_cache import get_cached_models, is_probe_in_backoff, store_cached_models, store_probe_failure
        from tchiko.streaming_stt import transcribe_live

        class _FailHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                ln = int(self.headers.get("Content-Length") or 0)
                if ln:
                    self.rfile.read(ln)
                body = b"error"
                self.send_response(500)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class _OkHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps({"data": [{"id": "ibm-granite/granite-speech-3.3-2b"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                ln = int(self.headers.get("Content-Length") or 0)
                if ln:
                    self.rfile.read(ln)
                body = b'{"text":"open terminal"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        fail_srv = ThreadingHTTPServer(("127.0.0.1", 0), _FailHandler)
        ok_srv = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
        threading.Thread(target=fail_srv.serve_forever, daemon=True).start()
        threading.Thread(target=ok_srv.serve_forever, daemon=True).start()
        self.addCleanup(fail_srv.server_close)
        self.addCleanup(fail_srv.shutdown)
        self.addCleanup(ok_srv.server_close)
        self.addCleanup(ok_srv.shutdown)

        fail_url = f"http://127.0.0.1:{fail_srv.server_address[1]}"
        ok_url = f"http://127.0.0.1:{ok_srv.server_address[1]}"
        dead_url = "http://127.0.0.1:9"

        store_cached_models("stt", fail_url, ["ibm-granite/granite-speech-3.3-2b"])
        store_probe_failure("stt", dead_url, cooldown_sec=30.0)
        cfg = {"voice": {"stt_base_url": fail_url, "speaches_url": ok_url}}

        # Primary fails -> backs off ONLY fail_url, preserves dead_url backoff, and fails over to ok_url
        text = transcribe_live(b"RIFF", cfg, timeout=2)
        self.assertEqual(text, "open terminal")
        self.assertTrue(is_probe_in_backoff("stt", fail_url))
        self.assertIsNone(get_cached_models("stt", fail_url))
        self.assertTrue(is_probe_in_backoff("stt", dead_url))
        self.assertIsNotNone(get_cached_models("stt", ok_url))

    def test_http_keepalive_reuse_for_transcribe_wav_vllm(self) -> None:
        import socketserver
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from tchiko.streaming_stt import transcribe_wav_vllm

        accepts = {"n": 0}

        class _CountingServer(ThreadingHTTPServer):
            def get_request(self):
                accepts["n"] += 1
                return super().get_request()

        class _KeepAliveHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                ln = int(self.headers.get("Content-Length") or 0)
                if ln:
                    self.rfile.read(ln)
                body = b'{"text":"check disk"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = _CountingServer(("127.0.0.1", 0), _KeepAliveHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_address[1]}"

        for _ in range(10):
            self.assertEqual(
                transcribe_wav_vllm(b"RIFF", base_url=url, model="granite", timeout=2),
                "check disk",
            )
        self.assertEqual(accepts["n"], 1)

    def test_vllm_and_tts_probes_share_model_probe_cache_and_backoff(self) -> None:
        import json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from tchiko.tts_runtime import pick_tts_target, probe_tts_models

        hits = {"models": 0, "health": 0}

        class _CosyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/v1/models"):
                    hits["models"] += 1
                    body = b"not found"
                    self.send_response(404)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.startswith("/health"):
                    hits["health"] += 1
                    body = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _CosyHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        cosy_url = f"http://127.0.0.1:{srv.server_address[1]}"

        # 1. Offline TTS endpoints enter negative backoff after first attempt -> 0 repeat calls
        offline_cfg = {"voice": {"tts_base_url": "http://127.0.0.1:9"}}
        with patch("tchiko.tts_runtime.tts_base_urls", return_value=["http://127.0.0.1:9"]):
            self.assertIsNone(pick_tts_target(offline_cfg))
            with patch("tchiko.tts_runtime.urllib.request.urlopen", side_effect=AssertionError("should be backed off")):
                self.assertIsNone(pick_tts_target(offline_cfg))
                self.assertEqual(probe_tts_models("http://127.0.0.1:9"), [])

        # 2. CosyVoice 404 /v1/models -> /health cached as tts_health
        with patch("tchiko.tts_runtime.tts_base_urls", return_value=[cosy_url]):
            t1 = pick_tts_target({})
            t2 = pick_tts_target({})
            self.assertIsNotNone(t1)
            self.assertEqual(t1, t2)
            self.assertEqual(hits["health"], 1)

        # 3. TchikoVoiceEngine._find_vllm_models shares model_probe_cache across instances
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg1 = ConfigManager(config_path=Path(tmp.name) / "s1.json")
        cfg2 = ConfigManager(config_path=Path(tmp.name) / "s2.json")
        e1 = TchikoVoiceEngine(cfg1)
        e2 = TchikoVoiceEngine(cfg2)
        with patch("tchiko.voice_engine.vllm_base_urls", return_value=["http://127.0.0.1:9"]):
            self.assertIsNone(e1._find_vllm_models())
            with patch("tchiko.voice_engine.urllib.request.urlopen", side_effect=AssertionError("should be backed off")):
                self.assertIsNone(e2._find_vllm_models())

    def test_silero_vad_zero_copy_onnx_matches_reference_floats(self) -> None:
        import numpy as np

        from tchiko.silero_vad import SILERO_WINDOW, SileroVAD, _pcm16_to_floats

        captured_inputs: list[np.ndarray] = []

        class _FakeInput:
            def __init__(self, name: str) -> None:
                self.name = name

        class _FakeSession:
            def get_inputs(self):
                return [_FakeInput("input"), _FakeInput("sr"), _FakeInput("state")]

            def run(self, _out, feed):
                captured_inputs.append(feed["input"].copy())
                val = float(np.clip(np.mean(np.abs(feed["input"])) * 2.0, 0.0, 1.0))
                return [np.array([[val]], dtype=np.float32), feed["state"]]

        pcm = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(320))
        ref_floats = np.array(_pcm16_to_floats(pcm), dtype=np.float32)
        ref_pad = np.zeros((1, SILERO_WINDOW), dtype=np.float32)
        ref_pad[0, : len(ref_floats)] = ref_floats

        vad = SileroVAD(scorer=None)
        if vad.backend == "silero-onnx" and vad._session is not None:
            real_prob = vad.speech_prob(pcm)
            ref_feed = {
                "input": ref_pad.reshape(1, -1),
                "sr": np.array(vad.sample_rate, dtype=np.int64),
                "state": np.zeros((2, 1, 128), dtype=np.float32),
            }
            ref_prob = float(np.asarray(vad._session.run(None, ref_feed)[0]).flat[0])
            self.assertAlmostEqual(real_prob, max(0.0, min(1.0, ref_prob)), places=6)

        vad._session = _FakeSession()
        vad._input_names = None
        vad._state = None
        vad.backend = "silero-onnx"
        prob = vad.speech_prob(pcm)
        self.assertGreater(prob, 0.1)
        self.assertEqual(len(captured_inputs), 1)
        self.assertEqual(float(np.max(np.abs(captured_inputs[0] - ref_pad))), 0.0)

    def test_realtime_ws_partial_close_delta_empty_done_silent_timeout_and_checkout_timeout(self) -> None:
        import base64
        import hashlib
        import json
        import socket as _sock
        import struct as _struct

        from tchiko.streaming_stt import (
            _checkout_ws,
            _transcribe_realtime_with_status,
            _ws_pool,
            close_realtime_ws_pool,
        )

        def _ws_recv_frame(conn: _sock.socket) -> tuple[int, bytes]:
            hdr = conn.recv(2)
            while len(hdr) < 2:
                c = conn.recv(2 - len(hdr))
                if not c:
                    return 0x8, b""
                hdr += c
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            n = hdr[1] & 0x7F
            if n == 126:
                n = _struct.unpack("!H", conn.recv(2))[0]
            elif n == 127:
                n = _struct.unpack("!Q", conn.recv(8))[0]
            mask = conn.recv(4) if masked else b""
            buf = b""
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    break
                buf += chunk
            if masked:
                buf = bytes(b ^ mask[i % 4] for i, b in enumerate(buf))
            return opcode, buf

        def _ws_send_frame(conn: _sock.socket, opcode: int, payload: bytes) -> None:
            hdr = bytearray([0x80 | (opcode & 0x0F)])
            n = len(payload)
            if n < 126:
                hdr.append(n)
            elif n < 65536:
                hdr.append(126)
                hdr.extend(_struct.pack("!H", n))
            else:
                hdr.append(127)
                hdr.extend(_struct.pack("!Q", n))
            conn.sendall(bytes(hdr) + payload)

        def _start_ws(behavior: str):
            srv = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
            srv.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(8)
            port = srv.getsockname()[1]
            accepts = {"n": 0}
            stop_flag = threading.Event()

            def _serve() -> None:
                srv.settimeout(0.2)
                while not stop_flag.is_set():
                    try:
                        conn, _ = srv.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    accepts["n"] += 1
                    try:
                        buf = b""
                        while b"\r\n\r\n" not in buf:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            buf += chunk
                        key = ""
                        for line in buf.decode("latin1").splitlines():
                            if line.lower().startswith("sec-websocket-key:"):
                                key = line.split(":", 1)[1].strip()
                        accept_val = base64.b64encode(
                            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
                        ).decode()
                        conn.sendall(
                            (
                                "HTTP/1.1 101 Switching Protocols\r\n"
                                "Upgrade: websocket\r\n"
                                "Connection: Upgrade\r\n"
                                f"Sec-WebSocket-Accept: {accept_val}\r\n\r\n"
                            ).encode()
                        )
                        conn.settimeout(2.0)
                        while not stop_flag.is_set():
                            op, data = _ws_recv_frame(conn)
                            if op == 0x8:
                                break
                            msg = json.loads(data.decode("utf-8"))
                            if msg.get("type") == "input_audio_buffer.commit":
                                if behavior == "partial_eof":
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps(
                                            {"type": "conversation.item.input_audio_transcription.partial", "transcript": "open"}
                                        ).encode(),
                                    )
                                    break
                                if behavior == "delta_empty_done":
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps(
                                            {"type": "response.audio_transcript.delta", "delta": {"text": "open "}}
                                        ).encode(),
                                    )
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps(
                                            {"type": "response.audio_transcript.delta", "delta": {"transcript": "terminal"}}
                                        ).encode(),
                                    )
                                    _ws_send_frame(
                                        conn,
                                        0x1,
                                        json.dumps({"type": "response.done", "transcript": ""}).encode(),
                                    )
                                if behavior == "silent_timeout":
                                    time.sleep(0.5)
                                    break
                    except Exception:
                        pass
                    finally:
                        try:
                            conn.close()
                        except Exception:
                            pass

            t = threading.Thread(target=_serve, daemon=True)
            t.start()
            return srv, port, accepts, stop_flag, t

        # 1. Partial followed by TCP EOF returns partial text immediately and does not pool closed socket
        close_realtime_ws_pool()
        srv, port, _acc, stop_flag, t = _start_ws("partial_eof")
        try:
            t0 = time.monotonic()
            txt, failed = _transcribe_realtime_with_status(
                b"RIFF",
                base_url=f"http://127.0.0.1:{port}",
                model="voxtral",
                timeout=3.0,
            )
            self.assertEqual(txt, "open")
            self.assertFalse(failed)
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(len(_ws_pool), 0)
        finally:
            stop_flag.set()
            srv.close()
            t.join(timeout=1.0)

        # 2. .delta frames + empty response.done breaks immediately, returns accumulated text, and reuses socket with reset timeout
        close_realtime_ws_pool()
        srv, port, accepts, stop_flag, t = _start_ws("delta_empty_done")
        try:
            partials: list[str] = []
            txt, failed = _transcribe_realtime_with_status(
                b"RIFF",
                base_url=f"http://127.0.0.1:{port}",
                model="voxtral",
                on_partial=partials.append,
                timeout=2.5,
            )
            self.assertEqual(partials, ["open", "terminal"])
            self.assertEqual(txt, "open terminal")
            self.assertFalse(failed)
            self.assertEqual(len(_ws_pool), 1)

            # Simulate leftover short recv_event slice timeout on pooled socket, verify _checkout_ws resets it
            pooled_ws = next(iter(_ws_pool.values()))
            assert pooled_ws._sock is not None
            pooled_ws._sock.settimeout(0.05)
            checked, reused = _checkout_ws(f"ws://127.0.0.1:{port}/v1/realtime?model=voxtral", {}, 7.5)
            self.assertTrue(reused)
            assert checked._sock is not None
            self.assertAlmostEqual(checked._sock.gettimeout() or 0.0, 7.5, places=2)
            # Return via close pool cleanup or run a second turn on a clean pool
            checked.close()

            txt2, failed2 = _transcribe_realtime_with_status(
                b"RIFF",
                base_url=f"http://127.0.0.1:{port}",
                model="voxtral",
                timeout=2.5,
            )
            self.assertEqual(txt2, "open terminal")
            self.assertFalse(failed2)
            txt3, failed3 = _transcribe_realtime_with_status(
                b"RIFF",
                base_url=f"http://127.0.0.1:{port}",
                model="voxtral",
                timeout=2.5,
            )
            self.assertEqual(txt3, "open terminal")
            self.assertFalse(failed3)
            self.assertEqual(accepts["n"], 2)
        finally:
            close_realtime_ws_pool()
            stop_flag.set()
            srv.close()
            t.join(timeout=1.0)

        # 3. Silent timeout with zero server messages sets transport_failed=True
        close_realtime_ws_pool()
        srv, port, _acc, stop_flag, t = _start_ws("silent_timeout")
        try:
            txt, failed = _transcribe_realtime_with_status(
                b"RIFF",
                base_url=f"http://127.0.0.1:{port}",
                model="voxtral",
                timeout=0.12,
            )
            self.assertIsNone(txt)
            self.assertTrue(failed)
        finally:
            close_realtime_ws_pool()
            stop_flag.set()
            srv.close()
            t.join(timeout=1.0)

    def test_sherpa_onnx_cache_key_distinguishes_recognizer_classes(self) -> None:
        import sys
        from types import ModuleType

        from tchiko.streaming_stt import _sherpa_recognizers, transcribe_sherpa_onnx

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        _sherpa_recognizers.clear()
        self.addCleanup(_sherpa_recognizers.clear)

        calls: list[str] = []

        class _RecA:
            @classmethod
            def from_transducer(cls, _model_dir: str):
                calls.append("A")
                return type("InstA", (), {"decode_wav_bytes": staticmethod(lambda _w: "alpha")})()

        class _RecB:
            @classmethod
            def from_transducer(cls, _model_dir: str):
                calls.append("B")
                return type("InstB", (), {"decode_wav_bytes": staticmethod(lambda _w: "beta")})()

        fake_mod = ModuleType("sherpa_onnx")
        fake_mod.OfflineRecognizer = _RecA  # type: ignore[attr-defined]
        cfg = {"voice": {"sherpa_model_dir": tmp.name}}

        with patch.dict(sys.modules, {"sherpa_onnx": fake_mod}):
            self.assertEqual(transcribe_sherpa_onnx(b"RIFF", cfg), "alpha")
            self.assertEqual(transcribe_sherpa_onnx(b"RIFF", cfg), "alpha")
            fake_mod.OfflineRecognizer = _RecB  # type: ignore[attr-defined]
            self.assertEqual(transcribe_sherpa_onnx(b"RIFF", cfg), "beta")
            self.assertIn((id(_RecA), tmp.name), _sherpa_recognizers)
            self.assertIn((id(_RecB), tmp.name), _sherpa_recognizers)
        self.assertEqual(calls, ["A", "B"])

    def test_stt_worker_exception_does_not_strand_queued_utterances(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: list[str] = []
        done = threading.Event()

        def _on_tx(text: str, _gen: int = 0) -> None:
            flushed.append(text)
            done.set()

        engine = TchikoVoiceEngine(cfg, on_transcript=_on_tx)
        engine._active = True
        engine.set_direct_execute_mode(True)
        first_entered = threading.Event()
        release_first = threading.Event()
        call_idx = 0

        def _boom_then_ok(_wav: bytes, on_partial=None) -> str:
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                first_entered.set()
                release_first.wait(2.0)
                raise RuntimeError("boom on first utterance")
            return "recovered queued utterance"

        with patch.object(engine, "transcribe_wav", side_effect=_boom_then_ok):
            engine._enqueue_or_start_stt(b"\x00\x00" * 1600, 200.0, 1, 0)
            self.assertTrue(first_entered.wait(1.0))
            engine._enqueue_or_start_stt(b"\x00\x00" * 1600, 200.0, 2, 0)
            release_first.set()
            self.assertTrue(done.wait(2.0))

        self.assertEqual(flushed, ["recovered queued utterance"])
        self.assertTrue(engine._stt_sem.acquire(blocking=False))
        engine._stt_sem.release()

    def test_is_utterance_incomplete_tightened_wh_and_punctuation_rules(self) -> None:
        self.assertFalse(is_utterance_incomplete("what port is nginx running on"))
        self.assertFalse(is_utterance_incomplete("what port is nginx running on?"))
        self.assertFalse(is_utterance_incomplete("turn dark mode on!"))
        self.assertTrue(is_utterance_incomplete("install docker on?"))
        self.assertTrue(is_utterance_incomplete("how do i install docker on"))
        self.assertTrue(is_utterance_incomplete("how do i install docker on?"))
        self.assertTrue(is_utterance_incomplete("what is the status of"))
        self.assertTrue(is_utterance_incomplete("what is the status of?"))


if __name__ == "__main__":
    unittest.main()


