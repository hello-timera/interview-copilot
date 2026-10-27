"""Optional microphone input and bounded-file transcription.

This adapter records continuous PCM input into finite WAV segments. It is
*not* a Realtime API client and does not identify speakers. Callers must label
the resulting turns as unknown unless a person assigns a speaker. Raw audio
stays in memory; this module never writes recordings to disk.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import io
import math
import os
import queue
import sys
import threading
import wave
from array import array
from collections.abc import AsyncIterator
from typing import Any


class AudioError(RuntimeError):
    """A microphone or transcription failure that can be shown in the TUI."""


_MAX_AUDIO_BYTES = 25_000_000
_MAX_RAW_BLOCKS = 32
_MAX_READY_CHUNKS = 4


def _validate_capture(seconds: float, sample_rate: int) -> int:
    if not math.isfinite(seconds) or not 0.1 <= seconds <= 60:
        raise AudioError("녹음 구간은 0.1초 이상 60초 이하로 설정해 주세요.")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int):
        raise AudioError("샘플 레이트는 정수여야 합니다.")
    if not 8000 <= sample_rate <= 192000:
        raise AudioError("샘플 레이트는 8,000~192,000Hz 범위여야 합니다.")
    return max(1, round(seconds * sample_rate))


def _load_sounddevice() -> Any:
    try:
        return importlib.import_module("sounddevice")
    except (ImportError, OSError) as exc:
        raise AudioError(
            "마이크 기능에는 audio 추가 패키지가 필요합니다: "
            "pip install '.[audio]'. Linux에서는 PortAudio도 확인해 주세요."
        ) from exc


def _pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    if not pcm or len(pcm) % 2:
        raise AudioError("유효한 16비트 PCM 녹음 데이터를 받지 못했습니다.")
    if sys.byteorder != "little":
        samples = array("h")
        samples.frombytes(pcm)
        samples.byteswap()
        pcm = samples.tobytes()
    target = io.BytesIO()
    with wave.open(target, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(pcm)
    return target.getvalue()


async def microphone_chunks(
    seconds: float = 8.0,
    *,
    device: int | str | None = None,
    sample_rate: int = 16000,
) -> AsyncIterator[bytes]:
    """Yield finite WAV segments while the microphone continues recording.

    The optional sounddevice dependency is loaded only when this iterator is
    started. The input callback feeds a bounded queue; a separate async task
    packs WAV segments while the caller may be awaiting a transcription.
    Buffer overflow stops capture and raises AudioError instead of silently
    losing audio. Closing/cancelling the iterator closes the input device.

    Use ``contextlib.aclosing`` or explicitly call ``aclose()`` if breaking out
    of an async-for loop. A final incomplete segment is discarded on close;
    the caller should make that visible when stopping microphone capture.
    """
    chunk_frames = _validate_capture(seconds, sample_rate)
    chunk_bytes = chunk_frames * 2
    sounddevice = _load_sounddevice()
    loop = asyncio.get_running_loop()
    raw: queue.Queue[bytes] = queue.Queue(maxsize=_MAX_RAW_BLOCKS)
    ready: asyncio.Queue[bytes] = asyncio.Queue(maxsize=_MAX_READY_CHUNKS)
    raw_ready = asyncio.Event()
    stopped = threading.Event()
    failed = threading.Event()
    failure_message: list[str] = []
    stream: Any = None
    producer: asyncio.Task[None] | None = None

    def fail(message: str) -> None:
        if not failed.is_set():
            failure_message.append(message)
            failed.set()
        stopped.set()

    def callback(indata: Any, frames: int, _time: Any, status: Any) -> None:
        if stopped.is_set():
            raise sounddevice.CallbackAbort
        if status:
            fail("마이크 입력이 누락되었습니다. 녹음을 멈췄습니다. 장치와 처리 속도를 확인해 주세요.")
            raise sounddevice.CallbackAbort
        block = bytes(indata)
        if len(block) != frames * 2:
            fail("마이크에서 예상과 다른 형식의 오디오가 들어와 녹음을 멈췄습니다.")
            raise sounddevice.CallbackAbort
        try:
            raw.put_nowait(block)
            loop.call_soon_threadsafe(raw_ready.set)
        except queue.Full:
            fail("마이크 입력 버퍼가 가득 차 녹음을 멈췄습니다. 누락 가능 구간을 다시 확인해 주세요.")
            raise sounddevice.CallbackAbort

    async def pack_chunks() -> None:
        pending = bytearray()
        try:
            while not stopped.is_set():
                await raw_ready.wait()
                raw_ready.clear()
                while not stopped.is_set():
                    try:
                        block = raw.get_nowait()
                    except queue.Empty:
                        break
                    pending.extend(block)
                    while len(pending) >= chunk_bytes:
                        pcm = bytes(pending[:chunk_bytes])
                        del pending[:chunk_bytes]
                        encoded = _pcm_to_wav(pcm, sample_rate)
                        try:
                            ready.put_nowait(encoded)
                        except asyncio.QueueFull:
                            fail(
                                "전사 대기 버퍼가 가득 차 녹음을 멈췄습니다. "
                                "서비스 응답을 기다린 뒤 다시 시작해 주세요."
                            )
                            return
        except asyncio.CancelledError:
            raise
        except Exception:
            fail("오디오 구간을 만드는 중 오류가 발생해 녹음을 멈췄습니다.")

    try:
        try:
            stream = sounddevice.RawInputStream(
                samplerate=sample_rate,
                blocksize=max(1, min(4096, round(sample_rate * 0.1))),
                device=device,
                channels=1,
                dtype="int16",
                callback=callback,
            )
            stream.start()
        except Exception as exc:
            raise AudioError(
                "마이크를 열지 못했습니다. 입력 장치·운영체제 마이크 권한·샘플 레이트를 확인해 주세요."
            ) from exc
        producer = loop.create_task(pack_chunks(), name="interview-audio-pack")
        while True:
            if failed.is_set():
                raise AudioError(failure_message[0])
            try:
                chunk = await asyncio.wait_for(ready.get(), timeout=0.1)
            except TimeoutError:
                if not getattr(stream, "active", True) and not failed.is_set():
                    raise AudioError("마이크 입력이 중단되었습니다. 장치를 확인한 뒤 다시 시작해 주세요.")
                continue
            if failed.is_set():
                raise AudioError(failure_message[0])
            yield chunk
    finally:
        stopped.set()
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.abort()
            with contextlib.suppress(Exception):
                stream.close()
        if producer is not None:
            producer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await producer


async def record_segment(
    seconds: float = 8.0,
    *,
    device: int | str | None = None,
    sample_rate: int = 16000,
) -> bytes:
    """Capture exactly one finite segment, close the microphone, and return WAV."""
    async with contextlib.aclosing(
        microphone_chunks(seconds, device=device, sample_rate=sample_rate)
    ) as segments:
        return await anext(segments)


def _validate_wav(wav_bytes: bytes) -> None:
    if not isinstance(wav_bytes, bytes) or not wav_bytes:
        raise AudioError("전사할 WAV 녹음이 없습니다.")
    if len(wav_bytes) > _MAX_AUDIO_BYTES:
        raise AudioError("녹음 구간이 25MB를 초과합니다. 더 짧은 구간으로 나눠 주세요.")
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as audio:
            if (
                audio.getnchannels() != 1
                or audio.getsampwidth() != 2
                or audio.getnframes() == 0
                or audio.getcomptype() != "NONE"
            ):
                raise AudioError("전사 입력은 비어 있지 않은 모노 16비트 PCM WAV여야 합니다.")
            if len(audio.readframes(audio.getnframes())) != audio.getnframes() * 2:
                raise AudioError("WAV 녹음 데이터가 잘렸습니다. 다시 녹음해 주세요.")
    except (wave.Error, EOFError) as exc:
        raise AudioError("유효한 WAV 녹음 파일이 아닙니다.") from exc


async def transcribe_wav(
    wav_bytes: bytes,
    *,
    api_key: str | None = None,
    model: str = "gpt-transcribe",
) -> str:
    """Send one WAV segment to OpenAI's file-transcription endpoint.

    Requests occur only when this function is called, require an API key, and
    have no automatic retry. No speaker role or punctuation reliability is
    inferred. Empty transcripts are returned as empty strings for the caller
    to ignore; API failures are explicit and never replaced by demo text.
    """
    key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
    if not key or not key.strip():
        raise AudioError("음성 전사에는 OPENAI_API_KEY가 필요합니다. 텍스트·데모 입력은 키 없이 사용할 수 있습니다.")
    if not model or not model.strip():
        raise AudioError("음성 전사 모델 이름을 설정해 주세요.")
    _validate_wav(wav_bytes)
    try:
        from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI
    except ImportError as exc:
        raise AudioError("음성 전사에 필요한 OpenAI 패키지가 없습니다. 프로젝트 의존성을 설치해 주세요.") from exc
    try:
        async with AsyncOpenAI(api_key=key, timeout=45.0, max_retries=0) as client:
            result = await client.audio.transcriptions.create(
                model=model,
                file=("interview-segment.wav", wav_bytes, "audio/wav"),
            )
        text = getattr(result, "text", None)
        if not isinstance(text, str):
            raise AudioError("음성 전사 응답에 유효한 텍스트가 없습니다.")
        return text.strip()
    except AudioError:
        raise
    except APITimeoutError as exc:
        raise AudioError("음성 전사 응답 시간이 초과되었습니다. 해당 구간을 다시 확인해 주세요.") from exc
    except APIConnectionError as exc:
        raise AudioError("음성 전사 서비스에 연결하지 못했습니다. 네트워크를 확인해 주세요.") from exc
    except APIStatusError as exc:
        if exc.status_code == 401:
            message = "음성 전사 API 인증에 실패했습니다. API 키를 확인해 주세요."
        elif exc.status_code == 429:
            message = "음성 전사 API 사용량 또는 요청 제한에 도달했습니다. 계정 상태를 확인해 주세요."
        else:
            message = f"음성 전사 API가 요청을 처리하지 못했습니다 (HTTP {exc.status_code}). 모델과 계정 설정을 확인해 주세요."
        raise AudioError(message) from exc
    except Exception as exc:
        raise AudioError("음성 전사를 완료하지 못했습니다. 모델 설정과 네트워크를 확인해 주세요.") from exc
