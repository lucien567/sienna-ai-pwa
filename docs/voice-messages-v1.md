# Voice messages V1

The private Home uses the original caption algorithms from
[`nonchaiovo/nest-voice-captions`](https://github.com/nonchaiovo/nest-voice-captions)
at commit `4fcbbf22a6b5ed10020eef37effee18014e4ec4a`. The unmodified source,
attribution and license are in `web/vendor/nest-voice-captions/`. This code is
permitted for personal non-commercial use and private forks only; its license
does not permit public redistribution or relicensing under broader terms. It is
not covered by any broader license applying to other Home files.

Configured speech providers receive the text selected for synthesis. Keys are
stored only in the ignored `backend/tts-settings.json`. The generated MP3 and
alignment are stored alongside the message in SQLite; deleting a message deletes
its associated audio. A generated clip remains playable after its configuration
is changed or deleted. Preview clips are separate and are reused for the same
configuration; preview generation may incur charges.

The daily cap applies to first attempts for extra voice messages in Asia/Shanghai.
An attempt is reserved before calling the provider, including failures that may
already have incurred charges. Reading existing messages and previews do not use
that cap. Audio synthesis is not automatically retried.

For providers without verified character/word timestamps, visual progress is an
explicit estimate and clicking text cannot seek. No speech recognition service is
called. Provider timestamps are accepted only when the supplied text matches the
caption core's validation; otherwise the player falls back to estimated progress.
The active server needs the dependency in `requirements.txt` before CosyVoice can
be used; replacing a running process is a separate user-controlled action.
