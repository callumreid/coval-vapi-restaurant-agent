# Bron and Sons Italian Eats — Vapi Voice Agent ("Tony")

Vapi-managed voice agent + Fly-hosted webhook for the **coval-restaurant** demo org.

## Stack

| Layer | Provider |
|---|---|
| Framework | Vapi (managed orchestration) |
| LLM | OpenAI `gpt-4o-mini` |
| STT | Deepgram `nova-3` |
| TTS | ElevenLabs (warm Italian-American host voice) |
| Webhook host | Fly.io (`coval-vapi-restaurant-agent`, region `sjc`, scale-to-zero) |

## Files

- `server.py` — FastAPI webhook handling Vapi `tool-calls`, `assistant-request`, `end-of-call-report`.
- `monitoring_cron.py` — Fly-machine-scheduled job that picks a random transcript from `pool/transcripts.json` and POSTs to `/v1/conversations:submit`.
- `pool/transcripts.json` — list of `{transcript: [...]}` entries sourced from real scheduled-sim outputs.
- `fly.toml` — Fly app config.
- `Dockerfile` — Python 3.12 slim, FastAPI/uvicorn entrypoint.

## Distinct failure mode

`book_reservation` returns `success: true` but silently corrupts the `date` field
by ±1 day on ~40% of calls. Tony must read back the date before ending the call —
when he skips that step, the "Reservation Booking Accuracy" LLM-binary metric fires NO.

## Deploy

```sh
fly deploy -a coval-vapi-restaurant-agent
```

## Secrets

```sh
fly secrets set -a coval-vapi-restaurant-agent \
  COVAL_API_KEY="..." \
  COVAL_AGENT_ID="..." \
  TONY_ASSISTANT_ID="..."
```

## Monitoring cron

```sh
fly machines run -a coval-vapi-restaurant-agent \
  --schedule=hourly \
  --restart=no \
  registry.fly.io/coval-vapi-restaurant-agent:latest \
  python monitoring_cron.py
```
