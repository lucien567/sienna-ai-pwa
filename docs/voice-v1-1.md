# Voice V1.1

The waveform uses decoded audio peaks and the current playback position. It
collapses after playback and retains its position while paused; message text is
never rewritten or highlighted. The original NEST caption code and its license
remain in place.

For the default ElevenLabs profile, the manual refresh calls the official
`GET /v1/user/subscription` API on the server. A 401 or 403 is reported as a
possible missing account/subscription read permission. On synthesis the
`character-cost` response header is saved as the actual per-request credit cost
when present; absent headers are shown as unknown. Cached playback shows
“已缓存” and does not call the provider again.

Emotion mode defaults to off. Automatic direction is a separate, time-limited
Codex CLI task, supplied with the conversation through the selected reply, the
speech text, and the enabled tags applicable to the current provider and model.
It never changes chat instructions or memory. The model chooses whether, where
and how many tags to apply; its output is validated against the allowed IDs and
original-text offsets. Invalid or unavailable direction falls back to plain
speech. Manual mode continues to use one selected tag. Only ElevenLabs
`eleven_v3` currently receives tags. The provider may occasionally read a tag
aloud; the voice and tags need real-world testing. Tagged provider timestamps
are withheld rather than mapped to the original text incorrectly.

Successful synthesis stores the exact applied tags, their offsets and the
direction outcome with the audio. Cached playback shows that saved record; old
clips without metadata display “暂无生成记录”. Changing tag labels or categories
does not change a cache key. When other settings no longer match an existing
clip, the listener can play the previous cached audio or explicitly choose a
new synthesis.

The tag library is stored separately in ignored `backend/voice-tags.json`;
without that file the built-in catalog is used. JSON export contains tag data
only. Import validates and previews changes before confirmation. Merge adds
unverified disabled custom entries; restore accepts recorded state while keeping
built-in raw tags intact. Conflicts and invalid entries are skipped explicitly.
Verified or rejected results require the specific model and voice ID; they never
imply that other models or voices were tested.

New cache identities include the message, spoken text, provider, model, voice,
configuration revision, applicable tags, mode and implementation version.
Cosmetic changes to tag names and categories do not invalidate a clip. V1 clips
without enough provenance are retained: when their old configuration cannot be
verified, playback offers an explicit choice between the old cached clip and
new synthesis. The latter may incur charges.
