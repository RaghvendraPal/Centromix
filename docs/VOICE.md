# Voice assistant (Remi): setup with the mount path

Remi listens for "Hey Remi" and answers aloud. **Speech is recognised on the device, inside the page, by a small WebAssembly engine. It is never sent
to Google, Microsoft or any other service.** Nothing for this ships in the repo or in the Docker image: you provide two files and mount them.
Without them Remi is typing-only (the microphone switch is greyed out) and everything else works.

> Before you use a speech model on a shared or company machine, check that the engine and model licences are approved by your organisation
> (open-source / AI-model review). The steps below are for local testing until that is done.

## What you need

| File | What it is | Where it comes from |
|---|---|---|
| `vosk.js` | The engine: the `vosk-browser` 0.0.8 build (`dist/vosk.js` in the npm package) | `npm pack vosk-browser@0.0.8`, then take `package/dist/vosk.js` |
| `model.tar.gz` | The speech model: a gzipped tar of one Vosk model folder (the small English model `vosk-model-small-en-us-0.15`, about 40 MB) | Download the model zip from the Vosk models page, unzip it, then `tar czf model.tar.gz vosk-model-small-en-us-0.15` |

The archive must be a **tar.gz whose single top folder is the model** (it contains `am/`, `conf/`, `graph/`, `ivector/`). A zip will not load.

## Steps

1. **Make the mount folder** (the host path that gets mounted into the UI container):

   ```bash
   mkdir -p ~/.agentic-hub/remi-vendor
   ```

2. **Put the two files in it**, with exactly these names:

   ```
   ~/.agentic-hub/remi-vendor/vosk.js
   ~/.agentic-hub/remi-vendor/model.tar.gz
   ```

3. **Check the files** are in place:

   ```bash
   just voice-check
   ```

4. **Start the stack with the voice mount.** `docker-compose.local-voice.yml` mounts the folder read-only into the UI container:

   ```
   host:       ~/.agentic-hub/remi-vendor
   container:  /app/components/remi/vendor      (read-only)
   ```

   ```bash
   just up-voice          # same as: COMPOSE_FILE=docker-compose.yml:docker-compose.local-voice.yml just up
   ```

   Use the same `COMPOSE_FILE` for every later `just deploy`, `just up` or `just down`, or the mount is dropped. A plain `just up` starts without voice.

5. **Allow the microphone.**
   - Browser: allow the microphone for the hub address when the browser asks (use the same address each time, for example `https://localhost:8443`).
   - Desktop app: macOS asks once for "Verge Central". If you pressed Don't Allow, switch it on under System Settings → Privacy & Security → Microphone.

6. **Check that it loaded.** Open any page: the Remi button (bottom right) turns from grey to active within a few seconds (the model is about 40 MB and loads once per page). Open its panel: the "Listen for Hey Remi" switch is enabled. Say "Hey Remi".

7. **Switch it on or off for everybody** in Admin → Integrations → General → "Remi voice assistant". Each person can also switch listening off in the Remi panel.

## Using it

- Say "Hey Remi" (or "Hi Remi", "OK Remi", "Remi"), or "Hey Remi, what needs my attention" in one go. Remi greets you once, listens, answers aloud and shows the exchange in the AI Assistant chat.
- After an answer it waits for a follow-up, then asks "Do you have any further commands for me?", then says it is on standby.
- A change (anything that needs approval) is never approved by voice: Remi asks you to confirm on screen.
- Answers are read with a voice installed on your computer (online voices are never used). For a clearer voice on a Mac, download an Enhanced or Premium voice under System Settings → Accessibility → Spoken Content → System voice → Manage Voices.

## Troubleshooting

| What you see | Cause and fix |
|---|---|
| The Remi switch stays grey, tooltip "not installed" | The files are missing or the container was started without the mount. Run `just voice-check`, then restart with `just up-voice`. |
| Grey for a long time | The model is still loading (first load of the page) or the archive is not a tar.gz with one model folder. Open the browser console: "Unrecognized archive format" means a wrong archive. |
| "Microphone blocked" | The browser or macOS blocked the microphone. Allow it for the hub address / "Verge Central", then reload. |
| It listens but never wakes | Your default input may be silent (for example a Bluetooth headset that is not sending sound). Remi tries the other inputs automatically; make sure the microphone you speak into is not muted. Speak the name clearly at the start: "Hey Remi". |
| It hears the name oddly | The small model sometimes writes the name as "remy" or "ramey"; both are accepted. More spellings can be added in `frontend/components/remi/core.js` (the wake word) and `offline.js` (corrections). |
| Spoken answers are missing | No voice installed on the device, or the browser holds speech until you have clicked the page once. The answer always appears in the chat. |

## Remove it

```bash
just down
rm -rf ~/.agentic-hub/remi-vendor
just up          # without the voice mount: Remi is typing-only again
```
