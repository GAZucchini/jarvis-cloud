# J.A.R.V.I.S. Cloud

Assistente personale di produttività in italiano basato su **FastAPI**, motori **LLM locali e cloud**, integrazione opzionale **Google Calendar / Gmail** (OAuth 2.0) e interfaccia web o desktop nativa (`pywebview`).

## Descrizione e architettura

J.A.R.V.I.S. combina modelli cloud o locali con un modello di sicurezza *human-in-the-loop*:

- **Backend API (`app/main.py`)**: espone `/api/health`, `/api/models`, `/api/settings`, `/api/chat/stream` (SSE), `/api/chat/history`, `/api/actions`, conferma/annulla azioni, oltre a servire `static/index.html`.
- **Catalogo modelli (`app/model_catalog.py`)**: elenca parser locale, modelli **Ollama** (probe `GET {OLLAMA_HOST}/api/tags`), endpoint **OpenAI-compatible** locale e provider cloud (Gemini, OpenAI, Anthropic, xAI, Mistral, DeepSeek, OpenRouter).
- **Orchestratore (`app/agent.py`)**:
  - Usa il **modello selezionato** dall'utente (non c'è fallback automatico verso il parser o un altro modello se la completion fallisce: ricevi un messaggio di errore in italiano).
  - Adattatori in `app/llm/` (nativi Gemini/Anthropic, OpenAI-compatible per gli altri provider e per Ollama/`/v1/chat/completions`).
  - **Fast-path locale** per comandi semplici di sola lettura e aiuto anche con un LLM selezionato (`Che impegni ho`, `Mostra le note`, `Mostra i promemoria`, `ciao`, `aiuto`).
  - Chat in **streaming** tramite eventi SSE (`delta`, `pending_action`, `error`, `done`).
- **Strumenti (`app/tools.py`)**:
  - **Sicuri (esecuzione automatica)**: `list_calendar_events`, `summarize_unread_emails`, `create_email_draft`, `save_note`, `list_notes`, `add_reminder`, `list_reminders`.
  - **Sensibili (conferma obbligatoria)**: `send_email` e `delete_file` non vengono **mai** eseguiti automaticamente dal modello; vengono sempre messi in coda in `pending_actions`. Solo dopo conferma manuale (`POST /api/actions/{id}/confirm`), `send_email` invia realmente tramite Gmail API (se configurato) mentre `delete_file` resta simulato.
  - Con `credentials.json` assente, Calendar e Gmail usano automaticamente dati mock senza mandare in crash l'app.
- **Persistenza (`app/storage.py`)**: database locale SQLite in `data/jarvis.db` per note, promemoria, bozze locali, cronologia chat e coda `pending_actions`.
- **Routing ibrido (`app/router.py`, `router_config.json`)**: il modello locale classifica la richiesta; una policy deterministica sceglie `local`, `cloud_fast` o `cloud_frontier`. `privacy_level=local_only` blocca il cloud; `redacted_ok` redige email, codici e IBAN (`app/privacy.py`) prima della chiamata cloud. Fallback `cloud_frontier → cloud_fast → local`, con stato `degraded_local` se un task complesso ripiega in locale. Le scritture Gmail/Calendar richiedono approvazione: `gmail.send` crea prima una bozza e una card in `pending_approvals` con chiave `message_id`.
- **Launcher desktop (`desktop.py`, `app/paths.py`, `JARVIS.spec`)**: avvia `uvicorn` in background e apre una finestra nativa con `pywebview`, compilabile in eseguibile Windows `--onedir --noconsole` tramite PyInstaller.

## Requisiti di sistema

- **Python**: 3.11+ (testato con Python 3.15 su Windows 11)
- **Sistema operativo**: Windows (supporto desktop nativo con `pywebview` e `avvia_jarvis.bat`); backend FastAPI compatibile anche con altri OS
- **Dipendenze principali** (`requirements.txt`):
  - `fastapi`, `uvicorn`, `python-dotenv`, `pydantic`
  - `google-genai`
  - `google-api-python-client`, `google-auth-oauthlib`, `google-auth-httplib2`
  - *(opzionali per build desktop)* `pywebview`, `pyinstaller`

## Installazione e configurazione

1. **Clona il repository**:
   ```bash
   git clone https://github.com/GAZucchini/jarvis-cloud.git
   cd jarvis-cloud
   ```

2. **Crea e attiva un ambiente virtuale**:
   ```powershell
   python -m venv venv
   venv\Scripts\activate
   ```

3. **Installa le dipendenze**:
   ```powershell
   pip install -r requirements.txt
   ```

4. **Configura le variabili d'ambiente** (oppure usa le **Impostazioni** in UI):
   ```powershell
   copy .env.example .env
   ```
   In `.env` puoi impostare chiavi e modelli per ogni provider (`GEMINI_*`, `OPENAI_*`, `ANTHROPIC_*`, `XAI_*`, `MISTRAL_*`, `DEEPSEEK_*`, `OPENROUTER_*`), host **Ollama** (`OLLAMA_HOST`, default `http://127.0.0.1:11434`) e endpoint **locale OpenAI-compatible** (`LOCAL_LLM_BASE_URL`, `LOCAL_LLM_API_KEY`).
   - **`LLM_PROVIDER` non seleziona più il modello attivo**: scegli il modello dal menu in header.
   - All'avvio, se non hai ancora un modello salvato e c'è **esattamente una** chiave cloud in `.env`, viene migrato automaticamente a quel provider; con più chiavi il backend resta sul parser interno finché non scegli un modello dalla UI.
   - Le chiavi salvate da **Impostazioni** hanno priorità su `.env`.

5. **(Opzionale) Configura Google Calendar e Gmail (OAuth 2.0)**:
   - Scarica le credenziali OAuth 2.0 desktop da Google Cloud Console e salvale nella root del progetto come `credentials.json`.
   - Al primo utilizzo di Calendar o Gmail si aprirà il browser per il consenso e verrà generato `token.json`.
   - Senza `credentials.json`, l'app continua a funzionare con dati mock.

> **Sicurezza:** `.env`, `credentials.json`, `token.json` e `data/jarvis.db` sono esclusi tramite `.gitignore` e non devono mai essere committati.

## Interfaccia

La UI in `static/` è una shell a pannelli su tema scuro nero: sessioni a sinistra, conversazione al centro, dettagli a destra (attività tool, risposte, note/promemoria, log SSE). Su mobile i pannelli diventano drawer. Il selettore mostra solo modelli cloud e locali; il parser interno resta un fallback di backend e non compare in interfaccia.

- **Sessioni** — `GET/POST /api/chat/sessions` e `PUT /api/chat/sessions/{id}/activate`. La cronologia esistente viene migrata in una sessione iniziale.
- **Composer** — Invio invia, Maiusc+Invio va a capo, allegati di testo, Stop interrompe lo stream lato client.
- **Markdown** — risposte assistente con blocchi codice e copia.
- **Tema** — scuro nero di default, con variante chiara. Token in `static/tokens.css`. Dettagli e gap Figma in `docs/ui-tokens.md`.

Scorciatoie: `Ctrl+K` cerca sessioni, `Ctrl+N` nuova chat, `Ctrl+B` comprime la sidebar, `/` mette il focus sul composer, `Esc` ferma lo streaming o chiude i drawer.

## Modelli, selettore e Impostazioni

Nel composer e nella sidebar:

- **Badge** — indica il modello corrente (provider cloud, Ollama o endpoint locale).
- **Selettore modello** — carica l'elenco da `GET /api/models` e mostra solo modelli cloud e locali (i non raggiungibili possono risultare non disponibili). Se il valore salvato è il parser interno e c'è almeno un modello visibile, la UI seleziona il primo disponibile. La scelta si salva con `PUT /api/models/selected`.
- **Impostazioni** — gestisce chiavi API cloud (salva/rimuovi in SQLite; le API espongono solo `configured` e `hint` con gli ultimi 4 caratteri), host Ollama e URL dell'endpoint compat locale (solo `localhost` / `127.0.0.1`).

### Ollama

1. Installa [Ollama](https://ollama.com) e avvialo (`ollama serve` se non parte in automatico).
2. Scarica un modello, ad es. `ollama pull qwen3.5:4b`.
3. Opzionale: imposta `OLLAMA_HOST` in `.env` o in Impostazioni (default `http://127.0.0.1:11434`).
4. Seleziona nel menu un modello `Ollama · …` quando compare dopo il probe.

### Endpoint locale OpenAI-compatible

Per LM Studio, llama.cpp server, vLLM in locale, ecc.: imposta `LOCAL_LLM_BASE_URL` (e opzionalmente `LOCAL_LLM_API_KEY`) in `.env` o in Impostazioni, poi scegli un modello `compat:…` dal selettore.

### Streaming chat

La UI invia i messaggi a `POST /api/chat/stream` e aggiorna la risposta man mano tramite eventi SSE (`status`, `delta`, `tool`, `pending_action`, `error`, `done`). Gli eventi `tool` sono additivi: i client precedenti possono ignorarli. Le azioni sensibili arrivano come `pending_action` e richiedono conferma come prima. `GET /api/chat/history` resta compatibile e ora include anche `session_id`. `GET /api/notes` e `GET /api/reminders` alimentano il pannello contesto.

### Nessun fallback automatico LLM

Con un modello LLM selezionato, se manca la chiave, il modello non è disponibile o la rete fallisce, **non** si torna al parser in silenzio: vedi un errore esplicito. Il parser interno non è selezionabile dalla UI; resta disponibile solo come fallback di backend quando non c'è ancora un modello configurato.

## Avvio e utilizzo

### Modalità web locale
Con `uvicorn`:
```powershell
uvicorn app.main:app --reload
```
Oppure su Windows con doppio clic su `avvia_jarvis.bat`. L'interfaccia è disponibile su `http://127.0.0.1:8000`.

### Modalità desktop nativa
Installa le dipendenze desktop (se non presenti):
```powershell
pip install pywebview pyinstaller
```
Avvia la finestra nativa:
```powershell
python desktop.py
```

### Compilazione eseguibile Windows (`.exe`)
```powershell
pyinstaller --clean --noconfirm JARVIS.spec
```
L'eseguibile viene generato in `dist\JARVIS\JARVIS.exe` (senza includere segreti né database). Per usarlo con i tuoi dati reali, copia manualmente in `dist\JARVIS\`: `.env`, `credentials.json`, `token.json` e `data\jarvis.db`.

## Esempi di comandi

- `Che impegni ho`
- `Riassumi le email`
- `Mostra le note` / `Crea una nota titolo: Spesa contenuto: Comprare il latte`
- `Mostra i promemoria` / `Ricordami di chiamare Marco domani`
- `Scrivi una bozza a mario@example.com per spostare la riunione`
- `Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani` *(richiede conferma)*
- `Elimina il file report.pdf` *(richiede conferma, esecuzione sempre simulata)*

## Test

Suite predefinita (senza rete verso i cloud):

```powershell
.\venv\Scripts\python.exe -m pytest -q
```

I test contrassegnati `live_ollama` sono **esclusi** di default (`pytest.ini`). Per una prova opzionale contro Ollama in esecuzione:

```powershell
$env:OLLAMA_LIVE=1
.\venv\Scripts\python.exe -m pytest tests/test_live_ollama.py -m live_ollama -v
```

Se Ollama non è avviato o `OLLAMA_LIVE` non è `1`, il test viene saltato. Richiede `OLLAMA_LIVE=1` e un'istanza Ollama su `127.0.0.1:11434`.

## Licenza

Questo progetto è distribuito sotto **licenza proprietaria** (*All Rights Reserved* / *Tutti i diritti riservati*). Vedi il file [LICENSE](./LICENSE) per i dettagli completi. Qualsiasi copia, modifica, distribuzione o uso non autorizzato senza permesso scritto esplicito dell'autore è vietato.
