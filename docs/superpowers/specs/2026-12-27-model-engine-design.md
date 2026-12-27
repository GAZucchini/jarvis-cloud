# Motore modelli locali e cloud

Data: 2026-12-27  
Progetto: J.A.R.V.I.S. Cloud  
Passo: 1 di 3

## Obiettivo

Rendere Jarvis capace di usare modelli scaricati sul PC e modelli cloud delle principali aziende AI. L’utente sceglie il modello dall’interfaccia attuale, configura le chiavi da `.env` o da Impostazioni, e riceve le risposte in streaming.

Questo documento copre solo il primo passo. I passi successivi, fuori da questa specifica, sono:

1. Collegare il workspace Aether al backend Jarvis.
2. Aggiungere i tool da coding agent (file, shell, diff).

## Decisioni già prese

- Architettura ibrida: adattatore nativo per Gemini (`google-genai`), adattatore nativo per Anthropic (API Messages), client OpenAI-compatible `/chat/completions` per tutti gli altri provider e per i runtime locali.
- Runtime locali: Ollama e un endpoint locale OpenAI-compatible (LM Studio, llama.cpp e simili).
- Provider cloud: OpenAI, Anthropic, Google Gemini, xAI, Mistral, DeepSeek, più il router OpenRouter.
- Chiavi: `.env` e schermata Impostazioni. Se la stessa chiave è in entrambi i posti, vince Impostazioni.
- Selettore modelli nell’interfaccia Jarvis attuale (`static/`). Aether non viene modificato.
- Se il modello supporta i tool, l’agente li usa. Se non li supporta, resta in chat e l’interfaccia lo segnala.
- Se il modello scelto non risponde: errore chiaro, nessuna sostituzione automatica con parser o altro modello.
- Risposte in streaming.
- Prova live opzionale su Ollama, spenta in CI.

## Fuori ambito

- Collegamento di `agent-ui/` (Aether).
- Tool filesystem, shell, GitHub, diff e rollback.
- Download o caricamento diretto di file GGUF dentro Jarvis.
- Fallback automatico su un altro modello o sul parser.
- SDK ufficiali distinti per OpenAI, xAI, Mistral, DeepSeek.
- Gateway esterno tipo LiteLLM.
- Cifratura delle chiavi nel portachiavi di Windows.

## Architettura

Jarvis resta un’app locale FastAPI. Il ciclo agente non dipende dal vendor: chiede al motore modelli di completare un turno, con o senza tool, e riceve testo oppure chiamate strumento.

```
UI Jarvis (static/)
    │  HTTP + SSE
    ▼
API FastAPI (app/main.py)
    │
    ├── catalogo modelli
    ├── deposito chiavi
    └── ciclo agente (app/agent.py)
            │
            ▼
        motore modelli
            ├── parser locale (nessuna rete)
            ├── adattatore Gemini
            ├── adattatore Anthropic
            └── adattatore OpenAI-compatible
                    ├── Ollama
                    ├── endpoint locale
                    ├── OpenAI, xAI, Mistral, DeepSeek, OpenRouter
```

### Unità

**Registro provider** (`app/providers.py`)  
Elenco fisso dei provider, con id, etichetta, tipo (`local` | `cloud` | `parser`), URL base predefinito, nome variabile `.env` della chiave, nome variabile del modello predefinito.

**Deposito chiavi e preferenze** (`app/settings_store.py`, tabelle SQLite)  
Legge e scrive chiavi, URL locali e modello selezionato. Espone solo stato mascherato verso l’API.

**Catalogo modelli** (`app/model_catalog.py`)  
Costruisce l’elenco visibile: parser sempre presente; modelli Ollama se il probe riesce; modelli dell’endpoint locale se configurato e raggiungibile; modelli cloud se la chiave del provider è presente.

**Adattatori** (`app/llm/`)  
Ogni adattatore implementa lo stesso contratto: `complete` per i test e per `/api/chat`, `stream` per la UI, rilevazione del supporto tool. Lo stream può produrre sia testo sia tool call.

**Ciclo agente** (`app/agent.py`)  
Resta responsabile di fast-path, esecuzione tool, conferme e cronologia. Delega al motore la chiamata al modello selezionato.

**API** (`app/main.py`)  
Nuovi endpoint per catalogo, selezione, impostazioni e chat in streaming. `/api/chat` resta disponibile e restituisce la risposta completa, per compatibilità e test.

**UI** (`static/index.html`)  
Selettore modello, badge capacità tool, pannello Impostazioni, rendering incrementale dello stream.

## Registro provider

| id | etichetta | tipo | URL base predefinito | chiave |
|---|---|---|---|---|
| `parser` | Parser locale | parser | — | — |
| `ollama` | Ollama | local | `http://127.0.0.1:11434` | nessuna |
| `compat` | Locale OpenAI-compatible | local | valore di `LOCAL_LLM_BASE_URL` | nessuna, salvo `LOCAL_LLM_API_KEY` se impostata |
| `gemini` | Google Gemini | cloud | SDK `google-genai` | `GEMINI_API_KEY` |
| `openai` | OpenAI | cloud | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| `anthropic` | Anthropic | cloud | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` |
| `xai` | xAI | cloud | `https://api.x.ai/v1` | `XAI_API_KEY` |
| `mistral` | Mistral | cloud | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` |
| `deepseek` | DeepSeek | cloud | `https://api.deepseek.com/v1` | `DEEPSEEK_API_KEY` |
| `openrouter` | OpenRouter | cloud | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |

Identificativo modello, stabile e persistibile:

- `parser`
- `ollama:<nome>`
- `compat:<nome>`
- `<provider>:<nome>` per i cloud, ad esempio `gemini:gemini-helium`

Ollama è interrogato sull’API nativa `GET /api/tags` per l’elenco e sull’endpoint OpenAI-compatible `/v1/chat/completions` per le completion. `OLLAMA_HOST` può sovrascrivere host e porta; se vuoto si usa `http://127.0.0.1:11434`.

L’endpoint locale usa `LOCAL_LLM_BASE_URL`, ad esempio `http://127.0.0.1:1234/v1`. L’elenco modelli arriva da `GET {base}/models`. Se l’URL è vuoto, il provider `compat` non compare.

Listing cloud, solo se la chiave è presente:

- OpenAI, xAI, Mistral, DeepSeek, OpenRouter: `GET {base}/models`
- Gemini: elenco modelli dell’SDK `google-genai`
- Anthropic: `GET https://api.anthropic.com/v1/models`

Se il listing remoto fallisce ma la chiave è presente, il catalogo mostra almeno il modello configurato (`GEMINI_MODEL`, `OPENAI_MODEL`, e analoghi) oppure un default del provider:

- Gemini: `gemini-helium`
- OpenAI: `gpt-4o-mini`
- Anthropic: `claude-3-5-haiku-latest`
- xAI: `grok-3-mini`
- Mistral: `mistral-small-latest`
- DeepSeek: `deepseek-chat`
- OpenRouter: `openrouter/auto`

`OPENAI_BASE_URL` resta supportato e, se impostato, sostituisce l’URL base di OpenAI. Non crea un provider extra.

Le chiamate verso host locali (`127.0.0.1`, `localhost`, `::1`) sono ammesse. Un URL locale non HTTP/HTTPS viene rifiutato.

## Deposito chiavi e preferenze

Nuove tabelle in `data/jarvis.db`:

- `app_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)`
- `provider_secrets(provider TEXT PRIMARY KEY, api_key TEXT NOT NULL, updated_at TEXT NOT NULL)`

Chiavi in `app_settings`:

- `selected_model`: identificativo del modello attivo. Default: `parser`.
- `ollama_host`: override opzionale.
- `local_llm_base_url`: override opzionale.

La chiave locale opzionale sta in `provider_secrets` con provider `compat`, e in `.env` come `LOCAL_LLM_API_KEY`.

Risoluzione di una chiave cloud o della chiave `compat`:

1. valore in `provider_secrets`, se non vuoto
2. altrimenti variabile `.env` corrispondente, se non è un placeholder

Risoluzione di `ollama_host` e `local_llm_base_url`:

1. valore in `app_settings`, se non vuoto
2. altrimenti `.env`
3. altrimenti default (solo per Ollama)

Le API di lettura non restituiscono mai la chiave intera. Restituiscono `configured: true|false` e `hint` con gli ultimi 4 caratteri, oppure stringa vuota se assente.

Il database resta in `.gitignore`. Le chiavi non vengono scritte nei log.

Salvare o cancellare una chiave ha effetto immediato sul catalogo e sulle chiamate successive, senza riavvio.

`LLM_PROVIDER` non seleziona più il modello attivo. Il modello attivo è solo `selected_model`. All’aggiornamento, se `selected_model` manca e in `.env` c’è una sola chiave cloud valida, Jarvis imposta quel provider e il suo modello predefinito; altrimenti resta `parser`.

## Catalogo modelli

`GET /api/models` restituisce:

```json
{
  "selected": "ollama:qwen3.5:4b",
  "models": [
    {
      "id": "parser",
      "label": "Parser locale",
      "provider": "parser",
      "group": "local",
      "available": true,
      "supports_tools": true
    }
  ]
}
```

Regole:

- Il parser è sempre in elenco, `supports_tools: true` perché esegue i comandi italiani già esistenti.
- Un modello cloud compare solo se la chiave del provider è configurata.
- Un modello Ollama o `compat` compare solo se il probe di listing riesce entro 1,5 secondi.
- Se il modello selezionato non è più disponibile, resta selezionato e compare comunque in `GET /api/models` con `available: false`. La chat mostra l’errore invece di cambiarlo.
- `supports_tools` parte da `true` per parser e cloud noti. Per Ollama e `compat` parte da `unknown` finché non c’è una prova; in UI `unknown` è trattato come “tool da verificare”. Dopo il primo turno, il valore osservato viene memorizzato in `app_settings` con chiave `tools:<model_id>`.

`PUT /api/models/selected` accetta `{ "id": "..." }`. Prima ricostruisce il catalogo. Poi accetta `parser`, l’id già selezionato, e qualsiasi id presente in quel catalogo. Rifiuta ogni altro id con HTTP 400. Un id accettato può essere al momento non disponibile, così l’utente può riselezionarlo quando torna online.

## Contratto adattatori

Ogni adattatore espone:

- `complete(request) -> { text, tool_calls }`
- `stream(request)`: iteratore di eventi. Ogni evento è uno di questi due oggetti:
  - `{"type": "delta", "text": "..."}`
  - `{"type": "tool_calls", "calls": [...]}`

`request` contiene: modello, messaggi, tool specs oppure `tools=None`, timeout.

Timeout:

- probe catalogo: 1,5 s
- completion e stream: 60 s per i cloud, 120 s per i locali

I tool inviati al modello sono quelli già definiti in `app/tools.py`. Le azioni sensibili restano in coda e richiedono conferma umana, indipendentemente dal provider.

Supporto tool:

1. Se `tools:<model_id>` è `false`, la richiesta parte senza tool.
2. Altrimenti la richiesta parte con tool.
3. Se il provider rifiuta i tool (HTTP 400 o errore equivalente che indica tool/function calling non supportati), Jarvis ritenta una sola volta senza tool, salva `tools:<model_id>=false` e segnala in UI che quel modello è solo chat.
4. Un errore di rete, auth o timeout non viene interpretato come “tool non supportati” e non cambia il modello selezionato.

Il parser non passa dagli adattatori LLM: resta il percorso `local_decide` già presente.

## Flusso chat

### Selezione

All’avvio la UI chiama `GET /api/health` e `GET /api/models`, popola il selettore e mostra il badge:

- `Parser locale`
- `Ollama · qwen3.5:4b · tool`
- `OpenAI · gpt-4o-mini · tool`
- `Ollama · nome · solo chat`
- `… · non disponibile`

Cambiare voce nel selettore chiama `PUT /api/models/selected`.

### Invio messaggio

La UI usa `POST /api/chat/stream` con `{ "message": "..." }` e legge Server-Sent Events.

Eventi:

- `status`: `{ "phase": "thinking" | "tool" | "streaming", "tool": "list_notes" | null }`
- `delta`: `{ "text": "..." }` frammento della risposta visibile
- `pending_action`: payload dell’azione sensibile, stesso schema di oggi
- `error`: `{ "message": "..." }`
- `done`: `{ "mode": "llm" | "local", "model": "...", "tool": "...", "supports_tools": true }`

Comportamento:

1. Il messaggio utente viene salvato in cronologia come oggi.
2. Se il modello attivo è `parser`, si usa il fast-path e il parser attuali; la risposta arriva come un unico `delta` e poi `done`.
3. Se il modello attivo è un LLM disponibile, ogni giro usa `stream`:
   - i `delta` di testo arrivano subito in UI;
   - se lo stream produce `tool_calls`, Jarvis esegue i tool sicuri, emette `status.phase=tool`, e apre un nuovo giro;
   - un’azione sensibile interrompe il ciclo, emette `pending_action` e `done`, senza eseguire l’azione;
   - se un giro produce solo testo, quello è la risposta finale.
   - il testo visibile di un giro con tool resta nella bolla; i giri successivi aggiungono il seguito nella stessa risposta.
4. A fine turno riuscito si salva in cronologia tutto il testo assistente mostrato. Se lo stream si interrompe, si salva il testo parziale già mostrato più una riga di errore, e la UI non duplica il messaggio.
5. `POST /api/chat` resta: esegue lo stesso turno con `complete` a ogni giro, concatena il testo finale e restituisce il JSON attuale (`reply`, `mode`, `tool`, `pending_action`) più `model`.

Il fast-path di sola lettura (`Che impegni ho`, note, promemoria, saluti, aiuto) resta attivo anche con un LLM selezionato, come oggi. `Riassumi le email` passa dal modello se il modello attivo è un LLM.

### Impostazioni

Pannello nella UI Jarvis, raggiungibile dall’header.

Per ogni provider cloud: stato chiave, campo password per incollarne una nuova, pulsante Salva, pulsante Rimuovi (cancella solo il valore salvato in UI; la chiave `.env` resta).

Per i locali: campo host Ollama, campo URL endpoint locale, stato raggiungibile / non raggiungibile dopo un probe.

Nessun campo mostra la chiave già salvata.

## Gestione errori

| Caso | Comportamento |
|---|---|
| Ollama spento o endpoint locale chiuso | I modelli non compaiono nel catalogo. Se erano selezionati, restano selezionati come non disponibili. |
| Chiave assente | I modelli di quel provider non compaiono. |
| Chiave rifiutata (401/403) | Errore in chat: chiave non valida per quel provider. Il modello resta selezionato. |
| Timeout o rete assente | Errore in chat con nome provider e modello. Nessun fallback. |
| Modello selezionato non disponibile | La chat non chiama altri modelli. Messaggio: modello non disponibile. |
| Stream interrotto | UI tiene il testo già arrivato, mostra l’errore, non reinvia da sola. |
| Tool non supportati | Un retry senza tool, poi chat e badge `solo chat`. |
| Provider sconosciuto o id modello ignoto | HTTP 400. |

I messaggi di errore sono in italiano e non includono chiavi, header di autorizzazione o corpi grezzi del provider.

Il fallback automatico al parser, oggi presente quando l’LLM fallisce, viene rimosso per i turni in cui è selezionato un LLM. Il parser si usa solo se il modello attivo è `parser`.

## API

Endpoint esistenti restano. Aggiunte:

- `GET /api/models`
- `PUT /api/models/selected`
- `GET /api/settings` — stato provider, hint chiavi, host locali, modello selezionato. Nessun segreto in chiaro.
- `PUT /api/settings/providers/{provider}` — body `{ "api_key": "..." }` per i cloud; per `ollama` body `{ "host": "..." }`; per `compat` body `{ "base_url": "...", "api_key": "..." }` con chiave opzionale.
- `DELETE /api/settings/providers/{provider}` — rimuove il segreto o l’override salvato in UI.
- `POST /api/chat/stream` — SSE.

`GET /api/health` aggiunge `model`, `supports_tools`, `available`.

## File previsti

- `app/providers.py` — registro
- `app/settings_store.py` — persistenza chiavi e preferenze
- `app/model_catalog.py` — listing e probe
- `app/llm/__init__.py`
- `app/llm/base.py` — contratto e tipi
- `app/llm/openai_compat.py`
- `app/llm/gemini.py`
- `app/llm/anthropic.py`
- `app/agent.py` — usa il modello selezionato, streaming, niente fallback LLM→parser
- `app/main.py` — nuovi endpoint
- `app/storage.py` — creazione tabelle impostazioni, se non spostata tutta in `settings_store`
- `static/index.html` — selettore, badge, impostazioni, stream
- `.env.example` e `README.md` — nuove variabili e uso del selettore
- test in `tests/`

`agent.py` oggi contiene parser, provider e formattazione. In questo passo si estraggono registro, catalogo, impostazioni e adattatori. Il parser italiano resta in `agent.py`.

## Test

Tutti i test automatici usano mock HTTP o adapter finti. Nessuna chiamata reale ai cloud.

Casi obbligatori:

- il parser è sempre nel catalogo
- Ollama compare solo se il probe mock riesce
- un cloud compare solo con chiave configurata
- la chiave UI vince sulla chiave `.env`
- `GET /api/settings` non contiene la chiave intera
- la selezione modello persiste dopo il riavvio del processo di test
- un adattatore mock può restituire testo oppure tool call
- un modello marcato senza tool non riceve tool specs
- un rifiuto tool provoca un solo retry senza tool
- errore 401, timeout e modello non disponibile non attivano parser né un altro modello
- lo stream concatena i `delta` nella risposta finale
- uno stream interrotto non duplica il messaggio in UI/cronologia
- regressione del ciclo tool e delle conferme `send_email` / `delete_file`
- il fast-path locale resta invariato

Prova live opzionale:

- marker pytest `live_ollama`
- attiva solo se `OLLAMA_LIVE=1` e `GET /api/tags` risponde
- invia un completamento breve a `qwen3.5:4b` o, se assente, al primo modello Ollama elencato
- in CI e nella suite predefinita il marker è escluso

## Criteri di successo

- Con Ollama acceso, `qwen3.5:4b` compare nel selettore e risponde in chat.
- Con una chiave cloud valida, i modelli di quel provider compaiono e rispondono in chat.
- L’utente cambia modello dalla UI senza riavviare.
- Le chiavi si possono salvare da Impostazioni e da `.env`.
- Un modello con tool continua a usare note, calendario, email e conferme.
- Un modello senza tool chatta e lo dichiara.
- Un modello spento produce un errore e resta selezionato.
- Le risposte LLM arrivano in streaming nella UI attuale.

## Passi successivi, non in questa specifica

1. Sostituire la demo Aether con un client reale di queste API.
2. Introdurre tool da coding agent, con lo stesso schema di conferma già usato per email e file.
