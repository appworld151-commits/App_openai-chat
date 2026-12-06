"""Optional alternative AI provider (any OpenAI-compatible HTTP API).

Gemini stays the default. This provider is used only when it is configured
(OPENAI_API_KEY plus the model variable of the capability) AND either selected
as the primary provider for a capability (TEXT_PROVIDER=openai ...) or needed
as a fallback after Gemini failed with a quota / rate-limit / server error.
It never pretends to bypass a quota: its own 429s are reported like any other.
"""
import base64
import re

import httpx


class ProviderHTTPError(Exception):
    """HTTP error from an alternative provider. `.code` mirrors google-genai."""

    def __init__(self, code: int, body: str = ""):
        self.code = code
        self.body = re.sub(r"(sk-[A-Za-z0-9_\-]{8,})", "[REDACTED]", body or "")[:500]
        super().__init__(f"HTTP {code}: {self.body}")


class OpenAICompat:
    def __init__(self, api_key: str, base_url: str, text_model: str = "",
                 image_model: str = "", stt_model: str = "", tts_model: str = "",
                 tts_voice: str = "alloy", max_output_tokens: int = 1800):
        self.api_key = api_key
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.text_model = text_model
        self.image_model = image_model
        self.stt_model = stt_model
        self.tts_model = tts_model
        self.tts_voice = tts_voice
        self.max_output_tokens = max_output_tokens

    def has(self, capability: str) -> bool:
        if not self.api_key:
            return False
        return bool({
            "text": self.text_model, "image": self.image_model,
            "edit": self.image_model, "stt": self.stt_model, "tts": self.tts_model,
        }.get(capability))

    def _post(self, path, timeout=120, **kwargs):
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(self.base_url + path, headers=headers, **kwargs)
        except httpx.TimeoutException as exc:
            raise ProviderHTTPError(504, "timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderHTTPError(502, type(exc).__name__) from exc
        if resp.status_code >= 400:
            raise ProviderHTTPError(resp.status_code, resp.text)
        return resp

    def chat(self, system: str, history, question: str) -> str:
        messages = [{"role": "system", "content": system}]
        for row in history:
            messages.append({"role": "user" if row["role"] == "user" else "assistant",
                             "content": row["content"]})
        messages.append({"role": "user", "content": question})
        resp = self._post("/chat/completions", json={
            "model": self.text_model, "messages": messages,
            "max_tokens": self.max_output_tokens, "temperature": 0.7})
        return (resp.json()["choices"][0]["message"].get("content") or "").strip()

    @staticmethod
    def _image_from(resp):
        item = (resp.json().get("data") or [{}])[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"]), "image/png"
        if item.get("url"):
            got = httpx.get(item["url"], timeout=60)
            got.raise_for_status()
            return got.content, got.headers.get("content-type", "image/png")
        raise ProviderHTTPError(502, "no image in response")

    def generate_image(self, prompt: str):
        resp = self._post("/images/generations", timeout=180, json={
            "model": self.image_model, "prompt": prompt, "n": 1})
        data, mime = self._image_from(resp)
        return data, mime, ""

    def edit_image(self, image: bytes, mime: str, instruction: str):
        resp = self._post("/images/edits", timeout=180,
                          data={"model": self.image_model, "prompt": instruction, "n": "1"},
                          files={"image": ("image.png", image, mime)})
        data, out_mime = self._image_from(resp)
        return data, out_mime, ""

    def transcribe(self, audio: bytes, mime: str) -> str:
        ext = {"audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/wav": "wav",
               "audio/x-wav": "wav", "audio/mp4": "m4a", "audio/aac": "aac",
               "audio/flac": "flac"}.get(mime, "ogg")
        resp = self._post("/audio/transcriptions", data={"model": self.stt_model},
                          files={"file": (f"audio.{ext}", audio, mime)})
        return (resp.json().get("text") or "").strip()

    def synthesize(self, text: str) -> bytes:
        """Opus/OGG bytes, suitable for Telegram voice messages."""
        resp = self._post("/audio/speech", json={
            "model": self.tts_model, "voice": self.tts_voice,
            "input": text[:1500], "response_format": "opus"})
        return resp.content
