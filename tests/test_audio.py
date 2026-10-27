from __future__ import annotations

import asyncio
import contextlib
import io
from types import SimpleNamespace
import wave

import pytest

from interview_copilot import audio


class FakeSoundDevice:
    class CallbackAbort(Exception):
        pass

    def __init__(self, *, emit: bool = True, burst: bool = False) -> None:
        self.emit = emit
        self.burst = burst
        self.streams = []

    def RawInputStream(self, **kwargs):
        device = self

        class Stream:
            active = False
            closed = False
            aborted = False
            task = None

            def start(self):
                self.active = True

                def send():
                    frames = kwargs["blocksize"]
                    try:
                        kwargs["callback"](b"\x01\x00" * frames, frames, None, False)
                    except device.CallbackAbort:
                        self.active = False

                async def emit():
                    while self.active:
                        if device.emit:
                            send()
                        await asyncio.sleep(0.002)

                if device.burst:
                    for _ in range(100):
                        if self.active:
                            send()
                else:
                    self.task = asyncio.create_task(emit())

            def abort(self):
                self.aborted = True
                self.active = False
                if self.task:
                    self.task.cancel()

            def close(self):
                self.closed = True

        stream = Stream()
        self.streams.append(stream)
        return stream


def test_pcm_wav_round_trip():
    pcm = b"\x01\x00" * 800
    encoded = audio._pcm_to_wav(pcm, 8000)
    with wave.open(io.BytesIO(encoded), "rb") as result:
        assert result.getnchannels() == 1
        assert result.getsampwidth() == 2
        assert result.getframerate() == 8000
        assert result.getnframes() == 800
        assert result.readframes(800) == pcm


@pytest.mark.parametrize("seconds", [0, -1, 61, float("nan"), float("inf")])
async def test_invalid_duration_does_not_open_microphone(monkeypatch, seconds):
    def forbidden():
        raise AssertionError("invalid capture must not access the microphone")

    monkeypatch.setattr(audio, "_load_sounddevice", forbidden)
    with pytest.raises(audio.AudioError, match="녹음 구간"):
        await audio.record_segment(seconds)


async def test_one_segment_closes_input_device(monkeypatch):
    fake = FakeSoundDevice()
    monkeypatch.setattr(audio, "_load_sounddevice", lambda: fake)
    data = await audio.record_segment(0.1, sample_rate=8000)
    audio._validate_wav(data)
    assert fake.streams[0].closed
    assert fake.streams[0].aborted


async def test_cancelling_pending_capture_closes_input_device(monkeypatch):
    fake = FakeSoundDevice(emit=False)
    monkeypatch.setattr(audio, "_load_sounddevice", lambda: fake)
    task = asyncio.create_task(audio.record_segment(0.1, sample_rate=8000))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.streams[0].closed
    assert fake.streams[0].aborted


async def test_input_overflow_is_explicit_and_closes_device(monkeypatch):
    fake = FakeSoundDevice(burst=True)
    monkeypatch.setattr(audio, "_load_sounddevice", lambda: fake)
    with pytest.raises(audio.AudioError, match="입력 버퍼"):
        await audio.record_segment(0.1, sample_rate=8000)
    assert fake.streams[0].closed


async def test_slow_consumer_gets_overflow_instead_of_silent_loss(monkeypatch):
    fake = FakeSoundDevice()
    monkeypatch.setattr(audio, "_load_sounddevice", lambda: fake)
    monkeypatch.setattr(audio, "_MAX_READY_CHUNKS", 1)
    async with contextlib.aclosing(audio.microphone_chunks(0.1, sample_rate=8000)) as chunks:
        await anext(chunks)
        await asyncio.sleep(0.05)
        with pytest.raises(audio.AudioError, match="전사 대기 버퍼"):
            await anext(chunks)
    assert fake.streams[0].closed


async def test_missing_key_never_calls_api(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(audio.AudioError, match="OPENAI_API_KEY"):
        await audio.transcribe_wav(audio._pcm_to_wav(b"\x00\x00" * 800, 8000))


@pytest.mark.parametrize("data", [b"", b"not a wav", b"RIFF\x00\x00\x00\x00WAVE"])
async def test_invalid_wav_rejected_before_api(data):
    with pytest.raises(audio.AudioError):
        await audio.transcribe_wav(data, api_key="test-key")


async def test_transcription_uploads_memory_wav_and_returns_text(monkeypatch):
    import openai

    seen = {}

    async def create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(text="  자료가 늦게 도착했습니다.  ")

    class Client:
        def __init__(self, **kwargs):
            seen["client_options"] = kwargs
            self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=create))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            seen["closed"] = True

    monkeypatch.setattr(openai, "AsyncOpenAI", Client)
    data = audio._pcm_to_wav(b"\x01\x00" * 800, 8000)
    result = await audio.transcribe_wav(data, api_key="test-key")
    assert result == "자료가 늦게 도착했습니다."
    assert seen["model"] == "gpt-transcribe"
    assert seen["file"] == ("interview-segment.wav", data, "audio/wav")
    assert seen["client_options"]["max_retries"] == 0
    assert seen["closed"]


async def test_api_error_does_not_echo_key_or_response_body(monkeypatch):
    import httpx
    import openai

    async def create(**kwargs):
        raise openai.APIStatusError(
            "sensitive-body-and-secret-key",
            response=httpx.Response(401, request=httpx.Request("POST", "https://api.openai.com/v1/audio/transcriptions")),
            body={"error": "sensitive-body-and-secret-key"},
        )

    class Client:
        def __init__(self, **kwargs):
            self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=create))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(openai, "AsyncOpenAI", Client)
    with pytest.raises(audio.AudioError) as error:
        await audio.transcribe_wav(audio._pcm_to_wav(b"\x01\x00" * 800, 8000), api_key="test-key")
    assert "인증" in str(error.value)
    assert "sensitive" not in str(error.value)
    assert "test-key" not in str(error.value)
