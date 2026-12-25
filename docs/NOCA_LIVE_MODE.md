# NOCA Live Mode experiment

This branch tries [NVIDIA NOCA](https://github.com/NVIDIA/NOCA) as an optional
backend for unmatched Live Mode commands. The current Live Mode path stays the
default.

## What NOCA is

NOCA is NVIDIA Open Computer Agent: a Go CLI, a Python computer-use agent, and
HTTPS controllers for a target desktop, browser, and terminal. The operator
runs `noca`, starts an OpenShell gateway, creates a sandbox, links a VM or
local desktop, and starts a task with:

```bash
noca task start <sandbox> --task-id <id> --query "..."
```

The agent plans, uses computer / browser / terminal tools, and records events.
Lite mode can send documented controller requests without a model.

NOCA is **not** a speech stack. The repository and CLI have no STT, TTS,
microphone, or Live Mode voice loop. It also does not replace Tchiko's matched
fast path (`try_instant_desktop_action`, `try_smart_app_or_url_launch`) or the
instant voice controls.

A NOCA task is a multi-step agent run with tool approvals. That is a different
job from making Live Mode replies feel instant.

## Flags

Settings → Live Mode can choose **NVIDIA NOCA** for unmatched commands and
**Gemini STT and TTS** for speech. The same choices are on Tchiko RC
Settings → Live Mode. Both stay off by default. Environment variables can
still turn them on:

| Variable | Role |
| --- | --- |
| `TCHIKO_LIVE_NOCA` | Set to `1` to try NOCA for unmatched Live Mode tasks |
| `TCHIKO_NOCA_BIN` | Optional path to the `noca` executable |
| `TCHIKO_NOCA_SANDBOX` | Linked sandbox name for `noca task start` |
| `TCHIKO_NOCA_TASK_TIMEOUT` | Seconds to wait for a started task (default 120) |
| `TCHIKO_LIVE_GEMINI_SPEECH` | Set to `1` to try Gemini STT/TTS before the current voice path |
| `GEMINI_API_KEY` | Gemini speech key. Can also be saved in the Environment window. Do not put the key in the repo |

When `TCHIKO_LIVE_NOCA` is unset, Live Mode uses the existing matcher,
Antigravity / engine, STT, and TTS path.

Probe the NOCA experiment without starting a task:

```bash
python3 -m tchiko.noca_live
```

## What this environment could run

The cloud VM used for this experiment installed the official `noca` 0.0.2
Linux amd64 CLI (commit `0807956d52a0da2664259973ceb5d1e9122dd00f`) and ran
documented commands. Results:

| Check | Result |
| --- | --- |
| `noca version` | `noca 0.0.2` |
| `noca --help` / `noca task --help` | Documented command groups only |
| `noca gateway start` | Failed: `docker` is not installed |
| `noca sandbox list` | Failed: no gateway configured |
| `noca vm add local --service-tag v0.0.2` | Downloaded and verified the controller package, then failed: secure service deployment requires systemd 250 or newer, systemd-creds, Bash, curl, GNU coreutils and passwordless sudo. This VM has systemd 255 and passwordless sudo, but `/run/systemd/system` is missing because PID 1 is `tini` |
| Nested virtualization / Multipass | No `/dev/kvm` |
| `GEMINI_API_KEY` | Not set. Gemini was not called |
| NVIDIA GPU / `nvidia-smi` | Not present |

NOCA's current requirements also say a Linux operator's protected VM store cannot complete managed controller deployment to a Linux target. That is a further host constraint even after systemd and Docker are present.

Because a task never started, this branch has **no measured Live Mode latency**.

## Integration plan

1. Keep the current Live Mode command path as the default.
2. On a host that can actually run NOCA, set `TCHIKO_LIVE_NOCA=1` only after
   `noca gateway start`, a linked sandbox, and `TCHIKO_NOCA_SANDBOX`.
3. Leave matched desktop commands and instant voice controls on the current
   path even when the flag is on.
4. Offer NOCA only for unmatched tasks. Casual talk stays on the current voice path, including Tchiko RC Live Mode.
5. If NOCA cannot start a task, fall back to the current unmatched path. After a task starts, keep that transcript on the NOCA path even if status, result, timeout, or approval handling fails.
6. If a newer live turn or stop-desktop control supersedes the waiting command, stop the NOCA task and do not speak or record the stale result.
7. Treat CLI status/result failures as errors. The documented approval state is `awaiting_feedback`. Live Mode cannot approve tools, so that task is stopped and the sandbox slot is released.
8. Use Gemini speech only when `TCHIKO_LIVE_GEMINI_SPEECH=1` **and**
   `GEMINI_API_KEY` is already in the environment. If the key is missing, skip
   Gemini and keep the current STT/TTS path.
9. Treat Gemini Transcribe 1 as clip transcription, not streaming STT. Instant
   replies would still need a later Live API pass (`gemini-transcribe-live-1`
   or a Live voice model) after a key is available. TTS uses
   `gemini-3.8-flash-lite-tts` through `POST /v1beta/interactions`.

## What is still needed

- A host with Docker, Cosign, a systemd user session, and either Multipass
  plus KVM or a registered local/remote desktop target whose controllers can
  actually deploy.
- A model-provider key for NOCA routes (`NVIDIA_API_KEY` or another documented
  router provider). That key is separate from Gemini.
- `GEMINI_API_KEY` in the environment if Gemini STT or TTS should be tried.
- A real Live Mode run after those pieces exist, then measured timings.
