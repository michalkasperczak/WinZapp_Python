# Telegram message sounds

- Bundled files: `telegram_message_current.ogg` (one bubble),
  `telegram_message_foreground.ogg` (two bubbles) and
  `telegram_message_background.ogg` (three small bubbles).
- Made for WinZapp by synthesis (a sine whose pitch rises exponentially, with
  an exponential decay), not taken from any recording or sound library, and
  contributed under the repository's license. The more bubbles, the further
  the message is from what is on screen.
- Level: the highest 400 ms loudness (ITU-R BS.1770) equals that of
  `message_background.ogg`, with the peak below -1 dBFS.
- Encoded with FFmpeg 4.4.1 to OGG Vorbis (`-map_metadata -1 -fflags +bitexact
  -flags:a +bitexact -c:a libvorbis -q:a 5`), 44.1 kHz stereo.
- `python -m winzapp_tools.telegram_message_sounds` makes all three again.
  With the same FFmpeg it gives the same bytes:

| File | SHA-256 |
|---|---|
| `telegram_message_current.ogg` | `debd7bfef9b508a3cf66d7ac6901a3f9ed161068258ca208292aa6dfb59e3606` |
| `telegram_message_foreground.ogg` | `47f82fc7a52672516265db321ae6620d860f54851dcf510cc6e44ff531815508` |
| `telegram_message_background.ogg` | `426c6670d143d34606c9f3dd7a61d066fefdf7b4f4911be9e3928128be789e3f` |
